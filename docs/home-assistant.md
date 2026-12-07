# Home Assistant: the parents' window

*What a parent wants is a glance: how much is left, for whom, and whether
someone just got a fresh hour.  Home Assistant is good at glances.*

The server publishes every child's account, as JSON, retained, whenever
anything about it changes:

```
screentime/v1/state/<child>
```

The payload (see `wire.md` for the full field list):

```json
{
  "available_s": 13500.0,      // what may still be spent
  "reserved_s": 900.0,         // bound by the open lease
  "chunk_s": 900.0,            // grants come in blocks of this length
  "blocked": false,
  "lease": {"device": "laptop", "remaining_s": 640.0, "reserved_s": 900.0},
  "updated_at": "2026-12-07T21:40:12Z"
}
```

Retained means a freshly restarted Home Assistant knows the state at once,
without waiting for the next booking.

## 1. A certificate for the dashboard

On the broker host (see `setup.md` §1 for the context):

```bash
sudo screentime-broker-setup client homeassistant
```

`homeassistant` is a fixed identity in the ACL: it may read everything the
server publishes -- state, acks -- and nothing a child may write.  Three
files result in `/etc/mosquitto/screentime/`:

```
ca.crt                 the CA (same file as every client has)
homeassistant.crt
homeassistant.key      private, 0600
```

Copy those three to the machine Home Assistant runs on.  The dashboard host
does not have to be the broker host; any machine that can reach port 8883
will do.

## 2. The MQTT integration

Settings → Devices & Services → MQTT → Configure (or add the integration
first).  Under the broker connection:

* host `broker.example.org`, port `8883`
* *Enable TLS*
* CA certificate: `ca.crt`
* client certificate: `homeassistant.crt`, client key: `homeassistant.key`
* client authentication: certificate only; there is no password here, the
  certificate *is* the identity (`use_identity_as_username` on the broker)

A warning about the common failure: if the integration reports *connection
refused*, port 8883 is not open; if it reports a TLS error, the certificate
does not carry the name the integration dialed.  The CA decides both.

## 3. Sensors, via `configuration.yaml`

One sensor per child; the JSON arrives as attributes, and two derived
sensors make the numbers speak in hours and minutes:

```yaml
# One block per child; ada stands for the account name.
mqtt:
  sensor:
    - name: "ada screen time"
      unique_id: screentime_ada_state
      state_topic: screentime/v1/state/ada
      value_template: "{{ value_json.available_s }}"
      unit_of_measurement: "s"
      json_attributes_topic: screentime/v1/state/ada
      json_attributes_template: >
        { "available_s": {{ value_json.available_s }},
           "reserved_s": {{ value_json.reserved_s }},
           "chunk_s": {{ value_json.chunk_s }},
           "blocked": {{ value_json.blocked | lower }},
           "lease_device": "{{ value_json.lease.device if value_json.lease else '' }}",
           "lease_remaining_s": {{ value_json.lease.remaining_s if value_json.lease else 0 }} }

template:
  - sensor:
      - name: "ada screen time left today"
        unique_id: screentime_ada_left_today
        unit_of_measurement: "min"
        state: >
          {{ (states('sensor.ada_screen_time') | float(0) / 60) | round(0) }}
      - name: "ada screen time running"
        unique_id: screentime_ada_running
        state: >
          {{ states('sensor.ada_screen_time') | float(0) > 0
             and state_attr('sensor.ada_screen_time', 'lease_device') != none
             and state_attr('sensor.ada_screen_time', 'lease_device') != '' }}
```

`available_s` is not a smooth counter: while a lease runs it sits one
`chunk_s` lower than the pure balance, and the unused part of a lease
returns when the lease settles.  For "how much is left today", read
`available_s`; for "is the child on the screen right now", read the
`lease` attributes.

## 4. A dashboard, ready to paste

Into any view (`Edit dashboard` → add card → Manual):

```yaml
type: vertical-stack
cards:
  - type: heading
    heading: Screen time
  - type: entities
    entities:
      - entity: sensor.ada_screen_time_left_today
        name: ada · minutes left
      - entity: sensor.ada_screen_time_running
        name: ada · on screen now
      - type: attribute
        entity: sensor.ada_screen_time
        attribute: lease_remaining_s
        name: ada · lease ends in
      - type: attribute
        entity: sensor.ada_screen_time
        attribute: chunk_s
        name: ada · granted in blocks of
  - type: gauge
    entity: sensor.ada_screen_time_left_today
    name: ada
    min: 0
    max: 180
    severity:
      green: 45
      yellow: 15
      red: 0
```

The gauge turns red when less than 15 minutes are left, which is the same
threshold the client's first warning uses.  Repeat the `entities` and
`gauge` blocks per child, with the entity names from §3.

## 5. Automations worth having

A parent's phone learns about a empty account before the child does:

```yaml
automation:
  - alias: screentime out of time
    trigger:
      - platform: numeric_state
        entity_id: sensor.ada_screen_time
        below: 300
    action:
      - service: notify.mobile_app_<your_phone>
        data:
          message: "ada has under 5 minutes of screen time left."
  - alias: screentime fresh hour
    trigger:
      - platform: state
        entity_id: sensor.ada_screen_time
    condition:
      - condition: template
        value_template: >
          {{ trigger.from_state is not none
             and trigger.to_state is not none
             and trigger.to_state.attributes.available_s >
                 trigger.from_state.attributes.available_s + 1800 }}
    action:
      - service: notify.mobile_app_<your_phone>
        data:
          message: "ada just received a grant; {{ (trigger.to_state.attributes.available_s / 3600) | round(1) }} h available."
```

## 6. What the dashboard cannot do

It reads.  It cannot grant, block or extend anything, because the ACL gives
the `homeassistant` identity no way to publish to the children's topics.
Whatever control parents want goes through `screentime-admin` on the
server -- deliberately, so that a compromise of the dashboard host cannot
reach the children.  If writing control from Home Assistant is ever wanted,
it should come as its own, separately certified identity with a narrow
ACL, not by widening this one.
