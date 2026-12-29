// SPDX-License-Identifier: GPL-3.0-or-later
// A short-lived, per-user app. No private configuration, network, or lock APIs.
#import <Cocoa/Cocoa.h>
#import <CoreServices/CoreServices.h>
#import <UserNotifications/UserNotifications.h>
#import <dispatch/dispatch.h>
#include <sys/stat.h>
#include <unistd.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <math.h>
#include <stdbool.h>

static BOOL german;
static BOOL manual;
static BOOL finishing;
static NSString *text;
static NSString *kind;
static NSTimeInterval issued;
static NSString *tr(NSString *de, NSString *en) { return german ? de : en; }

static BOOL currentUser(void) {
    struct stat s;
    if (stat("/dev/console", &s) != 0) return NO;
    if (s.st_uid == getuid()) return YES;
    return s.st_uid == 0 && [kind isEqualToString:@"denied"];
}

static BOOL fresh(void) {
    NSTimeInterval age = [[NSDate date] timeIntervalSince1970] - issued;
    return currentUser() && (manual || (age >= 0 && age <= 8));
}

static void finish(int code) {
    dispatch_async(dispatch_get_main_queue(), ^{
        if (finishing) return;
        finishing = YES;
        if (manual && code != 0 && currentUser()) {
            NSAlert *alert = [[NSAlert alloc] init];
            alert.messageText = tr(@"Zeitfarm · Testmitteilung", @"Zeitfarm · Test notification");
            if (code == 10 || code == 16) {
                alert.informativeText = tr(
                    @"Erlaube in Systemeinstellungen → Mitteilungen → Zeitfarm Hinweise die Mitteilungen und aktiviere den Hinweisstil „Schreibtisch“.",
                    @"Allow notifications in System Settings → Notifications → Zeitfarm Hinweise and enable Desktop alerts.");
            } else if (code == 18) {
                alert.informativeText = tr(
                    @"macOS hat den Test angenommen. Nach zwei Sekunden war er nicht in der Mitteilungszentrale aufgeführt.",
                    @"macOS accepted the test. It was not listed in Notification Center after two seconds.");
            } else {
                alert.informativeText = [NSString stringWithFormat:
                    tr(@"macOS konnte die Mitteilung nicht senden (Code %d).",
                       @"macOS could not send the notification (code %d)."), code];
            }
            [NSApp activateIgnoringOtherApps:YES];
            [alert runModal];
        }
        // Give the foreground presentation delegate a chance to respond.
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 400 * NSEC_PER_MSEC),
                       dispatch_get_main_queue(), ^{ exit(code); });
    });
}

static void post(UNUserNotificationCenter *center, UNNotificationSettings *settings) {
    if (!fresh()) { finish(13); return; }
    if (settings.authorizationStatus == UNAuthorizationStatusDenied) { finish(10); return; }
    if (manual && settings.alertSetting == UNNotificationSettingDisabled) {
        finish(16); return;
    }
    UNMutableNotificationContent *content = [[UNMutableNotificationContent alloc] init];
    content.title = @"Zeitfarm";
    content.body = text;
    if (manual && settings.lockScreenSetting == UNNotificationSettingDisabled) {
        content.body = tr(@"Test erfolgreich. Mitteilungen auf dem Sperrbildschirm sind ausgeschaltet.",
                          @"Test successful. Notifications on the Lock Screen are disabled.");
    }
    NSString *base = manual ? @"zeitfarm.test" : @"zeitfarm.status";
    NSString *prefix = [base stringByAppendingString:@"."];
    NSString *key = [prefix stringByAppendingString:[NSUUID UUID].UUIDString];
    UNNotificationRequest *request = [UNNotificationRequest requestWithIdentifier:key
                                                                         content:content trigger:nil];
    // Capture only predecessors. Never remove the identifier being posted.
    [center getDeliveredNotificationsWithCompletionHandler:^(NSArray<UNNotification *> *prior) {
        if (!fresh()) { finish(13); return; }
        NSMutableArray<NSString *> *old = [NSMutableArray array];
        for (UNNotification *note in prior) {
            NSString *identifier = note.request.identifier;
            if ([identifier isEqualToString:base] || [identifier hasPrefix:prefix])
                [old addObject:identifier];
        }
        [[UNUserNotificationCenter currentNotificationCenter] addNotificationRequest:request withCompletionHandler:^(NSError *err) {
            if (err) {
                if (manual) fprintf(stderr, "Zeitfarm: %s\n", err.localizedDescription.UTF8String);
                finish(12);
                return;
            }
            if (old.count) [[UNUserNotificationCenter currentNotificationCenter] removeDeliveredNotificationsWithIdentifiers:old];
            if (!manual) { finish(0); return; }
            fprintf(stderr, "Zeitfarm: accepted %s\n", key.UTF8String);
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC),
                           dispatch_get_main_queue(), ^{
                [[UNUserNotificationCenter currentNotificationCenter] getDeliveredNotificationsWithCompletionHandler:^(NSArray<UNNotification *> *notes) {
                    BOOL listed = NO;
                    for (UNNotification *note in notes)
                        if ([note.request.identifier isEqualToString:key]) listed = YES;
                    fprintf(stderr, "Zeitfarm: listed after 2s = %s\n", listed ? "yes" : "no");
                    finish(listed ? 0 : 18);
                }];
            });
        }];
    }];
}

@interface ZFNotices : NSObject <NSApplicationDelegate, UNUserNotificationCenterDelegate>
@end

@implementation ZFNotices
- (void)userNotificationCenter:(UNUserNotificationCenter *)center
       willPresentNotification:(UNNotification *)note
         withCompletionHandler:(void (^)(UNNotificationPresentationOptions))done {
    done(UNNotificationPresentationOptionBanner | UNNotificationPresentationOptionList);
}
- (void)applicationDidFinishLaunching:(NSNotification *)note {
    if (!fresh()) { finish(13); return; }
    UNUserNotificationCenter *center = [UNUserNotificationCenter currentNotificationCenter];
    center.delegate = self;
    [center getNotificationSettingsWithCompletionHandler:^(UNNotificationSettings *s) {
        if (s.authorizationStatus != UNAuthorizationStatusNotDetermined) {
            post(center, s);
            return;
        }
        if (!fresh()) { finish(13); return; }
        [center requestAuthorizationWithOptions:UNAuthorizationOptionAlert
                              completionHandler:^(BOOL granted, NSError *error) {
            if (error || !granted) { finish(error ? 11 : 10); return; }
            [center getNotificationSettingsWithCompletionHandler:^(UNNotificationSettings *settings) {
                post(center, settings);
            }];
        }];
    }];
}
@end

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (getuid() < 501 || getuid() != geteuid()) return 13;
        if (argc != 2) return 0; // A click on a delivered notice must not replay it.
        manual = strcmp(argv[1], "--test") == 0;
        german = [[[NSLocale preferredLanguages] firstObject] hasPrefix:@"de"];
        if (manual) {
            kind = @"test";
            text = tr(@"Die Testmitteilung ist angekommen.", @"Test notification received.");
        } else if (strcmp(argv[1], "--pipe") == 0) {
            unsigned char bytes[2049];
            size_t n = fread(bytes, 1, sizeof(bytes), stdin);
            if (!n || n >= sizeof(bytes) || ferror(stdin)) return 14;
            NSData *data = [NSData dataWithBytes:bytes length:n];
            id obj = [NSJSONSerialization JSONObjectWithData:data options:0 error:NULL];
            if (![obj isKindOfClass:[NSDictionary class]]) return 14;
            NSDictionary *row = obj;
            kind = row[@"kind"];
            text = row[german ? @"de" : @"en"];
            if (![row[@"at"] isKindOfClass:[NSNumber class]] ||
                ![kind isKindOfClass:[NSString class]] ||
                ![@[@"update",@"warning",@"denied"] containsObject:kind] ||
                ![text isKindOfClass:[NSString class]] || !text.length || text.length > 512) return 14;
            issued = [row[@"at"] doubleValue];
            if (!isfinite(issued)) return 14;
        } else return 14;
        if (!fresh()) return 13;
        NSBundle *bundle = [NSBundle mainBundle];
        if (![bundle.bundleIdentifier isEqualToString:@"de.zeitfarm.hinweise"]) return 17;
        // The daemon launches the bundle executable directly to pass a private pipe.
        // Register it in this user's Launch Services context before requesting access.
        LSRegisterURL((__bridge CFURLRef)bundle.bundleURL, false);
        NSApplication *app = [NSApplication sharedApplication];
        [app setActivationPolicy:NSApplicationActivationPolicyAccessory];
        static ZFNotices *delegate;
        delegate = [[ZFNotices alloc] init];
        app.delegate = delegate;
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (manual ? 75 : 18) * NSEC_PER_SEC),
                       dispatch_get_main_queue(), ^{ finish(15); });
        [app run];
    }
    return 0;
}
