// Local notifications for approvals + restart prompts. No APNs, no Mac:
// the WebDriverAgent runner app posts them itself.
#import <Foundation/Foundation.h>
#import <UserNotifications/UserNotifications.h>

extern void pb_notify_answer(const char *ident, int value);  // Rust: 1 allow, 0 deny, 2 opened
extern void pb_notify_log(const char *msg);                  // Rust log

@interface PBNotifyDelegate : NSObject <UNUserNotificationCenterDelegate>
@end

@implementation PBNotifyDelegate
- (void)userNotificationCenter:(UNUserNotificationCenter *)center
       willPresentNotification:(UNNotification *)notification
         withCompletionHandler:(void (^)(UNNotificationPresentationOptions))handler {
  if (@available(iOS 14.0, *)) {
    handler(UNNotificationPresentationOptionBanner | UNNotificationPresentationOptionList |
            UNNotificationPresentationOptionSound);
  } else {
    handler(UNNotificationPresentationOptionAlert | UNNotificationPresentationOptionSound);
  }
}

- (void)userNotificationCenter:(UNUserNotificationCenter *)center
    didReceiveNotificationResponse:(UNNotificationResponse *)response
             withCompletionHandler:(void (^)(void))handler {
  NSString *ident = response.notification.request.identifier;
  NSString *a = response.actionIdentifier;
  int v = -1;
  if ([a isEqualToString:@"PB_ALLOW"]) v = 1;
  else if ([a isEqualToString:@"PB_DENY"] || [a isEqualToString:UNNotificationDismissActionIdentifier]) v = 0;
  else if ([a isEqualToString:UNNotificationDefaultActionIdentifier]) v = 2;
  else if ([a isEqualToString:@"PB_STOP"]) v = 3;
  pb_notify_answer(ident.UTF8String, v);
  handler();
}
@end

static PBNotifyDelegate *gDelegate;

// Ask for permission once the app is up and in front (iOS ignores the request
// before that). Safe to call again: iOS only prompts while it's undecided.
void pb_notify_request(void) {
  dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(1.0 * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
    [[UNUserNotificationCenter currentNotificationCenter]
        requestAuthorizationWithOptions:(UNAuthorizationOptionAlert | UNAuthorizationOptionSound | UNAuthorizationOptionBadge)
                      completionHandler:^(BOOL granted, NSError *error) {
      pb_notify_log(granted ? "notifications: authorized"
                            : [[NSString stringWithFormat:@"notifications: NOT authorized (%@)", error] UTF8String]);
    }];
  });
}

void pb_notify_setup(void) {
  UNUserNotificationCenter *c = [UNUserNotificationCenter currentNotificationCenter];
  gDelegate = [PBNotifyDelegate new];
  c.delegate = gDelegate;
  UNNotificationAction *allow = [UNNotificationAction actionWithIdentifier:@"PB_ALLOW" title:@"Allow"
      options:UNNotificationActionOptionAuthenticationRequired | UNNotificationActionOptionForeground];
  UNNotificationAction *deny = [UNNotificationAction actionWithIdentifier:@"PB_DENY" title:@"Don't allow"
      options:UNNotificationActionOptionDestructive];
  UNNotificationCategory *approval = [UNNotificationCategory categoryWithIdentifier:@"PB_APPROVAL"
      actions:@[allow, deny] intentIdentifiers:@[] options:UNNotificationCategoryOptionCustomDismissAction];
  UNNotificationCategory *restart = [UNNotificationCategory categoryWithIdentifier:@"PB_RESTART"
      actions:@[] intentIdentifiers:@[] options:UNNotificationCategoryOptionNone];
  UNNotificationAction *stop = [UNNotificationAction actionWithIdentifier:@"PB_STOP" title:@"Turn off AI control"
      options:UNNotificationActionOptionDestructive];
  UNNotificationCategory *active = [UNNotificationCategory categoryWithIdentifier:@"PB_ACTIVE"
      actions:@[stop] intentIdentifiers:@[] options:UNNotificationCategoryOptionNone];
  UNNotificationCategory *info = [UNNotificationCategory categoryWithIdentifier:@"PB_INFO"
      actions:@[] intentIdentifiers:@[] options:UNNotificationCategoryOptionNone];
  [c setNotificationCategories:[NSSet setWithObjects:approval, restart, active, info, nil]];
  pb_notify_request();
}

// 2 authorized, 3 provisional, 4 ephemeral, 1 denied, 0 not determined, -1 timeout
int pb_notify_status(void) {
  __block int st = -1;
  dispatch_semaphore_t sem = dispatch_semaphore_create(0);
  [[UNUserNotificationCenter currentNotificationCenter] getNotificationSettingsWithCompletionHandler:^(UNNotificationSettings *s) {
    st = (int)s.authorizationStatus;
    dispatch_semaphore_signal(sem);
  }];
  dispatch_semaphore_wait(sem, dispatch_time(DISPATCH_TIME_NOW, 3 * NSEC_PER_SEC));
  return st;
}

int pb_notify_post(const char *ident, const char *title, const char *body, const char *category, double delay) {
  UNMutableNotificationContent *content = [UNMutableNotificationContent new];
  content.title = [NSString stringWithUTF8String:title];
  content.body = [NSString stringWithUTF8String:body];
  content.categoryIdentifier = [NSString stringWithUTF8String:category];
  content.sound = [UNNotificationSound defaultSound];
  if (@available(iOS 15.0, *)) {
    content.interruptionLevel = UNNotificationInterruptionLevelActive;
  }
  // mascot thumbnail (attachments move the file, so attach a fresh copy)
  NSString *art = [[NSBundle mainBundle] pathForResource:@"mascot" ofType:@"png"];
  if (art) {
    NSString *tmp = [NSTemporaryDirectory() stringByAppendingPathComponent:
                         [NSString stringWithFormat:@"pb-%@.png", NSUUID.UUID.UUIDString]];
    if ([[NSFileManager defaultManager] copyItemAtPath:art toPath:tmp error:nil]) {
      UNNotificationAttachment *att = [UNNotificationAttachment attachmentWithIdentifier:@"mascot"
          URL:[NSURL fileURLWithPath:tmp] options:nil error:nil];
      if (att) content.attachments = @[ att ];
    }
  }
  UNNotificationTrigger *trigger = delay > 0
      ? [UNTimeIntervalNotificationTrigger triggerWithTimeInterval:delay repeats:NO] : nil;
  UNNotificationRequest *req = [UNNotificationRequest requestWithIdentifier:[NSString stringWithUTF8String:ident]
                                                                    content:content trigger:trigger];
  __block int rc = -1;
  dispatch_semaphore_t sem = dispatch_semaphore_create(0);
  [[UNUserNotificationCenter currentNotificationCenter] addNotificationRequest:req withCompletionHandler:^(NSError *e) {
    rc = e ? 1 : 0;
    if (e) pb_notify_log([[NSString stringWithFormat:@"notification failed: %@", e] UTF8String]);
    dispatch_semaphore_signal(sem);
  }];
  dispatch_semaphore_wait(sem, dispatch_time(DISPATCH_TIME_NOW, 3 * NSEC_PER_SEC));
  return rc;
}

void pb_notify_remove(const char *ident) {
  NSArray *ids = @[[NSString stringWithUTF8String:ident]];
  UNUserNotificationCenter *c = [UNUserNotificationCenter currentNotificationCenter];
  [c removeDeliveredNotificationsWithIdentifiers:ids];
  [c removePendingNotificationRequestsWithIdentifiers:ids];
}
