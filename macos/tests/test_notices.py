# SPDX-License-Identifier: GPL-3.0-or-later
"""Copy into the updated client source tree, run with python3 -B -m unittest."""
import asyncio
import json
import time
import unittest
from unittest.mock import patch, call
from types import SimpleNamespace
from screentime import mac, notices as n, wire
from screentime.config import ClientConfig


class Notices(unittest.TestCase):
    def setUp(self):
        self.now = 17
        self.sent, self.events = [], []
        self.m = mac.Meter(ClientConfig("private","device","name",True),self,self,False,
            lambda *_: self.events.append(('lock', None)),lambda _,b:self.on_notice('update',b),
            urgent_notification=lambda _,b:self.on_notice('warning',b),
            denial_notification=lambda *_: self.events.append(('denied',n.reason_text(self.m.denial_reason))))
        self.m.observe(True, SimpleNamespace(id="sid"))
        self.m.step()

    def boottime(self):
        return self.now

    monotonic = boottime

    def send(self, topic, data):
        self.sent.append(wire.decode(data))

    def on_notice(self, kind, body):
        self.assertIsNotNone(n.wording(body),body)
        self.events.append((kind,n.wording(body)))

    def receive(self, msg):
        self.m.receive(wire.topic_down("private","device"),wire.encode(msg))

    def grant(self, seconds, **kw):
        self.receive(wire.message(wire.LEASE,self.sent[0]['id'],lease='lease',
            action=wire.GRANTED if seconds else wire.LOCK,
            granted_s=seconds,remaining_s=seconds,**kw))

    def test_planned_pause(self):
        self.grant(940)
        self.receive(wire.message(wire.PAUSE_NOTICE, "op", lease="lease", delay=300))
        self.assertIn("pausieren deine Bildschirmzeit in 5:00", self.events[-1][1][0])
        self.now += 240
        self.m.step()
        self.assertIn("1:00", self.events[-1][1][0])
        self.receive(wire.message(wire.PAUSE_NOTICE, "cancel", lease="lease", delay=None))
        self.assertIn("aufgehoben", self.events[-1][1][0])

    def test_credit_thresholds_and_expiry(self):
        self.grant(940)
        for secs in [900, 301, 300, 60, 59, 10, 0]:
            self.now=17+940-secs
            self.m.step()
        self.assertEqual([k for k,t in self.events],['update','update','update','warning','warning','lock','denied'])
        german=[t[0] for _,t in self.events if t]
        self.assertIn('Nur noch 15 Minuten Bildschirmzeit.',german)
        self.assertIn('Nur noch 5 Minuten Bildschirmzeit.',german)
        self.assertIn('Nur noch 1 Minute Bildschirmzeit.',german)

    def test_downtime_not_credit(self):
        self.grant(302,reason=wire.DOWNTIME)
        for elapsed in [2,242,243,302]:
            self.now=17+elapsed
            self.m.step()
        self.assertEqual([k for k,t in self.events],['update','update','warning','lock','denied'])
        self.assertIn('Auszeit',self.events[1][1][0])
        self.assertIn('Auszeit',self.events[2][1][0])
        self.assertIn('Auszeit',self.events[-1][1][0])
        self.assertNotIn('aufgebraucht',self.events[-1][1][0])

    def test_short_grant(self):
        self.grant(21)
        self.m.step()
        self.assertIn('21 Sekunden',self.events[0][1][0])

    def test_credit_resumption_and_pause(self):
        self.grant(0,reason=wire.PAUSED)
        self.assertEqual(self.events[0][0],'lock')
        self.assertIn("pausiert",self.events[1][1][0])
        self.m.observe(True,None)
        self.receive(wire.message(wire.CREDIT_CHANGED,"credit",credited_s=123,left_s=4001,blocked=True,resumed=False))
        self.assertIn('2 min 3 s',self.events[-1][1][0])
        self.assertIn('1 h 6 min 41 s',self.events[-1][1][0])
        self.assertIn('Pause',self.events[-1][1][0])
        self.receive(wire.message(wire.CREDIT_CHANGED,"resumed",credited_s=0,left_s=4001,blocked=False,resumed=True))
        self.assertIn('freigegeben',self.events[-1][1][0])

    def test_dry_run_does_not_claim_locked(self):
        self.m.dry_run=True
        self.grant(0,reason=wire.NO_CREDIT)
        self.assertNotIn('denied',[k for k,t in self.events])

    def test_unlimited(self):
        self.grant(180,unlimited=True)
        self.assertIn("unbegrenzt",self.events[-1][1][0])

    def test_denial_and_private_strings(self):
        self.assertIn('aufgebraucht',n.reason_text(wire.NO_CREDIT)[0])
        self.assertIn('aufgebraucht',n.reason_text(wire.TIME_UP)[0])
        self.assertNotIn('private',str(n.reason_text("private")))
        self.assertIsNone(n.wording("Screen time available: private."))
        self.assertIsNone(n.wording('No arbitrary text'))
        self.assertIsNone(n.wording('X'*1000))

    def test_uid_switch_stale_and_private_pipe(self):
        with patch.object(n.os,'stat',return_value=SimpleNamespace(st_uid=503)) as st, \
             patch.object(n.subprocess,'run',return_value=SimpleNamespace(returncode=0)) as run:
            n.send(503,'denied',n.reason_text(wire.PAUSED),time.time()-10)
            run.assert_not_called()
            n.send(503,'update',("de","en"),time.time())
            args, kw=run.call_args
            self.assertEqual(args[0][:9], ["/bin/launchctl","asuser","503","/usr/bin/sudo","-n","-H","-u","#503","--"])
            self.assertEqual(args[0][-1],"--pipe")
            self.assertEqual(json.loads(kw["input"])["de"],"de")
            self.assertNotIn("de",args[0])
            st.return_value.st_uid=502
            n.send(503,'denied',n.reason_text(wire.PAUSED),time.time())
            st.return_value.st_uid=0
            n.send(503,'update',("de","en"),time.time())
            self.assertEqual(run.call_count,1)
            n.send(503,'denied',n.reason_text(wire.PAUSED),time.time())
            self.assertEqual(run.call_count,2)

class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_latest_state_wins(self):
        sender=n.Notices(502)
        with patch.object(n,'send') as send:
            sender.notify("","Screen time available: 2 min.")
            sender.urgent("","Only 1 minute of screen time left.")
            sender.denied(wire.DOWNTIME)
            await sender.worker
            send.assert_called_once()
            self.assertEqual(send.call_args.args[1:3],('denied',n.reason_text(wire.DOWNTIME)))

    async def test_errors_are_nonfatal(self):
        sender=n.Notices(502)
        with self.assertLogs("zeitfarm.notices","ERROR"),patch.object(n,'send',side_effect=OSError):
            sender.denied(wire.DOWNTIME)
            await sender.worker
        with patch.object(n,'send') as send:
            sender.denied(wire.PAUSED)
            await sender.worker
            send.assert_called_once()

    async def test_resumption_during_lock_supersedes_stale_notice(self):
        sender=n.Notices(502)
        with patch.object(n,'send') as send:
            sender.denied(wire.NO_CREDIT)
            await asyncio.sleep(.23)
            sender.notify("","Screen time has been enabled again. Account balance: 5 min.")
            await sender.worker
            send.assert_called_once()
            self.assertEqual(send.call_args.args[1],'update')
            self.assertIn("freigegeben",send.call_args.args[2][0])
