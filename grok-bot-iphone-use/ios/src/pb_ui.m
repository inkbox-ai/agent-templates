// "Inkbox Remote" status screen, shown inside the WebDriverAgent runner app
// instead of a black screen. Polls the Rust side (pb_status_json) once a second.
#import <UIKit/UIKit.h>
#import <UserNotifications/UserNotifications.h>

extern char *pb_status_json(void);
extern void pb_string_free(char *s);
extern void pb_ui_action(const char *action);
extern void pb_notify_log(const char *msg);

#define RGB(r, g, b) [UIColor colorWithRed:(r) / 255.0 green:(g) / 255.0 blue:(b) / 255.0 alpha:1]

static UIColor *cText(void) { return UIColor.whiteColor; }
static UIColor *cDim(void) { return RGB(190, 174, 218); }   // brand #BEAEDA
static UIColor *cCard(void) { return [UIColor colorWithRed:62 / 255.0 green:42 / 255.0 blue:83 / 255.0 alpha:0.85]; }  // #3E2A53
static UIColor *cGreen(void) { return RGB(61, 220, 132); }
static UIColor *cYellow(void) { return RGB(255, 200, 87); }
static UIColor *cPink(void) { return RGB(249, 177, 181); }   // brand #F9B1B5
static UIColor *cRed(void) { return RGB(255, 90, 95); }

@interface PBRow : UIView
@property(nonatomic, strong) UILabel *value;
@property(nonatomic, strong) UIView *dot;
@property(nonatomic, strong) UILabel *detail;
@end

@implementation PBRow
- (instancetype)initWithTitle:(NSString *)title {
  if ((self = [super initWithFrame:CGRectZero])) {
    UILabel *t = [UILabel new];
    t.text = title;
    t.textColor = cDim();
    t.font = [UIFont systemFontOfSize:15 weight:UIFontWeightMedium];
    _dot = [UIView new];
    _dot.layer.cornerRadius = 5;
    _value = [UILabel new];
    _value.textColor = cText();
    _value.font = [UIFont systemFontOfSize:16 weight:UIFontWeightSemibold];
    _value.textAlignment = NSTextAlignmentRight;
    _detail = [UILabel new];
    _detail.textColor = cDim();
    _detail.font = [UIFont systemFontOfSize:13];
    _detail.textAlignment = NSTextAlignmentRight;
    _detail.numberOfLines = 2;
    for (UIView *v in @[ t, _dot, _value, _detail ]) {
      v.translatesAutoresizingMaskIntoConstraints = NO;
      [self addSubview:v];
    }
    [NSLayoutConstraint activateConstraints:@[
      [t.leadingAnchor constraintEqualToAnchor:self.leadingAnchor],
      [t.topAnchor constraintEqualToAnchor:self.topAnchor constant:10],
      [_value.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
      [_value.centerYAnchor constraintEqualToAnchor:t.centerYAnchor],
      [_dot.widthAnchor constraintEqualToConstant:10], [_dot.heightAnchor constraintEqualToConstant:10],
      [_dot.trailingAnchor constraintEqualToAnchor:_value.leadingAnchor constant:-8],
      [_dot.centerYAnchor constraintEqualToAnchor:_value.centerYAnchor],
      [_detail.topAnchor constraintEqualToAnchor:_value.bottomAnchor constant:2],
      [_detail.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
      [_detail.leadingAnchor constraintGreaterThanOrEqualToAnchor:self.leadingAnchor constant:40],
      [_detail.bottomAnchor constraintEqualToAnchor:self.bottomAnchor constant:-10],
    ]];
  }
  return self;
}
- (void)set:(NSString *)value color:(UIColor *)color detail:(NSString *)detail {
  self.value.text = value;
  self.dot.backgroundColor = color;
  self.detail.text = detail ?: @"";
}
@end

@interface PBStatusVC : UIViewController
@property(nonatomic, strong) PBRow *tunnel, *control, *notifs;
@property(nonatomic, strong) UILabel *actions, *address, *expiry, *toast;
@property(nonatomic, strong) UISwitch *sw;
@property(nonatomic, strong) UILabel *swState, *swDetail;
@property(nonatomic, strong) UIView *swCard;
@property(nonatomic, assign) NSInteger notifStatus;
@end

@implementation PBStatusVC

- (UIView *)card:(NSArray<UIView *> *)items title:(NSString *)title {
  UIView *card = [UIView new];
  card.backgroundColor = cCard();
  card.layer.cornerRadius = 20;
  UIStackView *st = [[UIStackView alloc] initWithArrangedSubviews:@[]];
  st.axis = UILayoutConstraintAxisVertical;
  st.spacing = 2;
  if (title) {
    UILabel *h = [UILabel new];
    h.text = title.uppercaseString;
    h.textColor = cDim();
    h.font = [UIFont systemFontOfSize:12 weight:UIFontWeightBold];
    [st addArrangedSubview:h];
    [st setCustomSpacing:8 afterView:h];
  }
  for (UIView *v in items) [st addArrangedSubview:v];
  st.translatesAutoresizingMaskIntoConstraints = NO;
  [card addSubview:st];
  [NSLayoutConstraint activateConstraints:@[
    [st.leadingAnchor constraintEqualToAnchor:card.leadingAnchor constant:18],
    [st.trailingAnchor constraintEqualToAnchor:card.trailingAnchor constant:-18],
    [st.topAnchor constraintEqualToAnchor:card.topAnchor constant:16],
    [st.bottomAnchor constraintEqualToAnchor:card.bottomAnchor constant:-14],
  ]];
  return card;
}

- (UIButton *)button:(NSString *)title color:(UIColor *)color action:(SEL)sel {
  UIButton *b = [UIButton buttonWithType:UIButtonTypeSystem];
  [b setTitle:title forState:UIControlStateNormal];
  [b setTitleColor:color forState:UIControlStateNormal];
  b.titleLabel.font = [UIFont systemFontOfSize:17 weight:UIFontWeightSemibold];
  b.backgroundColor = cCard();
  b.layer.cornerRadius = 16;
  [b.heightAnchor constraintEqualToConstant:52].active = YES;
  [b addTarget:self action:sel forControlEvents:UIControlEventTouchUpInside];
  return b;
}

- (void)viewDidLoad {
  [super viewDidLoad];
  CAGradientLayer *g = [CAGradientLayer layer];
  g.colors = @[ (id)RGB(30, 20, 42).CGColor, (id)RGB(74, 58, 108).CGColor ];
  g.frame = UIScreen.mainScreen.bounds;
  [self.view.layer insertSublayer:g atIndex:0];

  UIScrollView *scroll = [UIScrollView new];
  scroll.translatesAutoresizingMaskIntoConstraints = NO;
  scroll.alwaysBounceVertical = YES;
  [self.view addSubview:scroll];

  NSString *octoPath = [[NSBundle mainBundle] pathForResource:@"mascot" ofType:@"png"];
  UIImageView *octo = [[UIImageView alloc] initWithImage:[UIImage imageWithContentsOfFile:octoPath]];
  octo.contentMode = UIViewContentModeScaleAspectFit;
  [octo.heightAnchor constraintEqualToConstant:150].active = YES;

  UILabel *title = [UILabel new];
  title.text = @"Inkbox Remote";
  title.textColor = cText();
  title.font = [UIFont systemFontOfSize:32 weight:UIFontWeightBold];
  title.textAlignment = NSTextAlignmentCenter;
  UILabel *sub = [UILabel new];
  sub.text = @"Lets your AI agent see and use this iPhone, with your permission.";
  sub.textColor = cDim();
  sub.font = [UIFont systemFontOfSize:15];
  sub.numberOfLines = 0;
  sub.textAlignment = NSTextAlignmentCenter;

  // ---- the AI-control switch (OFF every time the app opens) ----
  UILabel *swTitle = [UILabel new];
  swTitle.text = @"AI agent control";
  swTitle.textColor = cText();
  swTitle.font = [UIFont systemFontOfSize:20 weight:UIFontWeightBold];
  self.swState = [UILabel new];
  self.swState.font = [UIFont systemFontOfSize:15 weight:UIFontWeightBold];
  self.sw = [UISwitch new];
  self.sw.onTintColor = cGreen();
  [self.sw addTarget:self action:@selector(switched) forControlEvents:UIControlEventValueChanged];
  [self.sw setContentHuggingPriority:UILayoutPriorityRequired forAxis:UILayoutConstraintAxisHorizontal];
  UIStackView *names = [[UIStackView alloc] initWithArrangedSubviews:@[ swTitle, self.swState ]];
  names.axis = UILayoutConstraintAxisVertical;
  names.spacing = 2;
  UIStackView *swRow = [[UIStackView alloc] initWithArrangedSubviews:@[ names, self.sw ]];
  swRow.alignment = UIStackViewAlignmentCenter;
  self.swDetail = [UILabel new];
  self.swDetail.textColor = cDim();
  self.swDetail.font = [UIFont systemFontOfSize:14];
  self.swDetail.numberOfLines = 0;
  self.swCard = [self card:@[ swRow, self.swDetail ] title:nil];
  [(UIStackView *)self.swCard.subviews.firstObject setCustomSpacing:10 afterView:swRow];
  self.swCard.layer.borderWidth = 2;

  self.tunnel = [[PBRow alloc] initWithTitle:@"Inkbox tunnel"];
  self.control = [[PBRow alloc] initWithTitle:@"Automation engine"];
  self.notifs = [[PBRow alloc] initWithTitle:@"Notifications"];
  UIView *status = [self card:@[ self.tunnel, self.control, self.notifs ] title:@"Status"];

  self.actions = [UILabel new];
  self.actions.numberOfLines = 0;
  self.actions.textColor = cText();
  self.actions.font = [UIFont monospacedSystemFontOfSize:13 weight:UIFontWeightRegular];
  UIView *recent = [self card:@[ self.actions ] title:@"Recent agent actions"];

  self.address = [UILabel new];
  self.address.textColor = cText();
  self.address.font = [UIFont monospacedSystemFontOfSize:13 weight:UIFontWeightRegular];
  self.address.numberOfLines = 0;
  self.expiry = [UILabel new];
  self.expiry.textColor = cDim();
  self.expiry.font = [UIFont systemFontOfSize:13];
  self.expiry.numberOfLines = 0;
  UIView *about = [self card:@[ self.address, self.expiry ] title:@"This phone"];


  self.toast = [UILabel new];
  self.toast.textColor = cGreen();
  self.toast.font = [UIFont systemFontOfSize:14 weight:UIFontWeightMedium];
  self.toast.textAlignment = NSTextAlignmentCenter;
  self.toast.numberOfLines = 0;

  UIStackView *st = [[UIStackView alloc]
      initWithArrangedSubviews:@[ octo, title, sub, self.swCard, status, recent, about, self.toast ]];
  st.axis = UILayoutConstraintAxisVertical;
  st.spacing = 14;
  [st setCustomSpacing:4 afterView:octo];
  [st setCustomSpacing:6 afterView:title];
  [st setCustomSpacing:22 afterView:sub];
  st.translatesAutoresizingMaskIntoConstraints = NO;
  [scroll addSubview:st];
  UILayoutGuide *safe = self.view.safeAreaLayoutGuide;
  [NSLayoutConstraint activateConstraints:@[
    [scroll.leadingAnchor constraintEqualToAnchor:self.view.leadingAnchor],
    [scroll.trailingAnchor constraintEqualToAnchor:self.view.trailingAnchor],
    [scroll.topAnchor constraintEqualToAnchor:safe.topAnchor],
    [scroll.bottomAnchor constraintEqualToAnchor:self.view.bottomAnchor],
    [st.leadingAnchor constraintEqualToAnchor:scroll.frameLayoutGuide.leadingAnchor constant:20],
    [st.trailingAnchor constraintEqualToAnchor:scroll.frameLayoutGuide.trailingAnchor constant:-20],
    [st.topAnchor constraintEqualToAnchor:scroll.contentLayoutGuide.topAnchor constant:12],
    [st.bottomAnchor constraintEqualToAnchor:scroll.contentLayoutGuide.bottomAnchor constant:-30],
  ]];

  self.expiry.text = [self expiryText];
  [NSTimer scheduledTimerWithTimeInterval:1.0 target:self selector:@selector(refresh) userInfo:nil repeats:YES];
  [self refresh];
}

- (UIStatusBarStyle)preferredStatusBarStyle { return UIStatusBarStyleLightContent; }

- (NSString *)expiryText {
  NSString *p = [[NSBundle mainBundle] pathForResource:@"embedded" ofType:@"mobileprovision"];
  NSData *d = p ? [NSData dataWithContentsOfFile:p] : nil;
  if (!d) return @"";
  NSRange a = [d rangeOfData:[@"<?xml" dataUsingEncoding:NSUTF8StringEncoding] options:0 range:NSMakeRange(0, d.length)];
  NSRange b = [d rangeOfData:[@"</plist>" dataUsingEncoding:NSUTF8StringEncoding] options:0 range:NSMakeRange(0, d.length)];
  if (a.location == NSNotFound || b.location == NSNotFound) return @"";
  NSData *xml = [d subdataWithRange:NSMakeRange(a.location, NSMaxRange(b) - a.location)];
  NSDictionary *pl = [NSPropertyListSerialization propertyListWithData:xml options:0 format:nil error:nil];
  NSDate *exp = pl[@"ExpirationDate"];
  if (!exp) return @"";
  NSDateFormatter *f = [NSDateFormatter new];
  f.dateFormat = @"EEE MMM d, HH:mm";
  NSInteger days = (NSInteger)floor([exp timeIntervalSinceNow] / 86400.0);
  return [NSString stringWithFormat:@"App signature expires %@ (%ld day%@ left). Reinstall from the Mac before then.",
                                    [f stringFromDate:exp], (long)MAX(days, 0), days == 1 ? @"" : @"s"];
}

- (void)refresh {
  [[UNUserNotificationCenter currentNotificationCenter] getNotificationSettingsWithCompletionHandler:^(UNNotificationSettings *s) {
    self.notifStatus = s.authorizationStatus;
  }];
  char *raw = pb_status_json();
  if (!raw) return;
  NSData *data = [NSData dataWithBytes:raw length:strlen(raw)];
  pb_string_free(raw);
  NSDictionary *j = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
  if (![j isKindOfClass:NSDictionary.class]) return;

  NSString *tun = j[@"tunnel"] ?: @"";
  if ([tun isEqualToString:@"connected"]) [self.tunnel set:@"Connected" color:cGreen() detail:nil];
  else if ([tun hasPrefix:@"connect"] || [tun hasPrefix:@"reconnect"] || [tun isEqualToString:@"starting"])
    [self.tunnel set:@"Connecting…" color:cYellow() detail:nil];
  else [self.tunnel set:@"Offline" color:cRed() detail:tun];

  double until = [j[@"session_until"] doubleValue];
  double now = [NSDate date].timeIntervalSince1970;
  BOOL approvals = [j[@"approvals"] boolValue];
  BOOL on = [j[@"on"] boolValue];
  long mins = [j[@"minutes"] longValue];
  if (!self.sw.isTracking) [self.sw setOn:(on || !approvals) animated:YES];
  self.sw.enabled = approvals;
  if (!approvals) {
    self.swState.text = @"ALWAYS ON";
    self.swState.textColor = cYellow();
    self.swDetail.text = @"Approvals are turned off in this phone's config, so the agent never has to ask.";
    self.swCard.layer.borderColor = cYellow().CGColor;
  } else if (on) {
    long left = MAX(0, (long)(until - now));
    self.swState.text = @"ON";
    self.swState.textColor = cGreen();
    self.swDetail.text = [NSString stringWithFormat:
        @"Your agent can see and tap this iPhone. Turns off by itself after %ld min without activity (%ld:%02ld left). "
        @"Flip the switch or use the notification to stop it now.", mins, left / 60, left % 60];
    self.swCard.layer.borderColor = cGreen().CGColor;
  } else {
    self.swState.text = @"OFF";
    self.swState.textColor = cPink();
    self.swDetail.text = @"Your agent can't see or touch this iPhone. When it needs to, you get a notification: "
                         @"tap Allow to turn control on, or flip the switch yourself.";
    self.swCard.layer.borderColor = [UIColor colorWithWhite:1 alpha:0.12].CGColor;
  }

  if ([j[@"revoked"] boolValue]) [self.control set:@"Stopped by iOS" color:cRed() detail:@"Quit and reopen the app"];
  else if ([j[@"wda_ready"] boolValue]) [self.control set:@"Running" color:cGreen() detail:@"Shows \"Automation Running\""];
  else if (on) [self.control set:@"Starting…" color:cYellow() detail:nil];
  else [self.control set:@"Off" color:cDim() detail:@"Starts only when you allow AI control"];

  NSInteger ns = self.notifStatus;
  if (ns == UNAuthorizationStatusAuthorized || ns == 3 || ns == 4) [self.notifs set:@"On" color:cGreen() detail:nil];
  else if (ns == UNAuthorizationStatusDenied)
    [self.notifs set:@"Off" color:cRed() detail:@"Turn on in Settings so the agent can ask"];
  else [self.notifs set:@"Not set" color:cYellow() detail:nil];

  NSArray *evs = j[@"events"];
  if (evs.count == 0) {
    self.actions.text = @"Nothing yet.";
    self.actions.textColor = cDim();
  } else {
    NSMutableArray *lines = [NSMutableArray array];
    NSDateFormatter *f = [NSDateFormatter new];
    f.dateFormat = @"HH:mm:ss";
    for (NSDictionary *e in evs) {
      NSDate *t = [NSDate dateWithTimeIntervalSince1970:[e[@"t"] doubleValue]];
      [lines addObject:[NSString stringWithFormat:@"%@  %@", [f stringFromDate:t], e[@"text"]]];
    }
    self.actions.text = [lines componentsJoinedByString:@"\n"];
    self.actions.textColor = cText();
  }
  self.address.text = [NSString stringWithFormat:@"https://%@", j[@"host"] ?: @""];
}

- (void)switched {
  pb_ui_action(self.sw.isOn ? "on" : "off");
  self.toast.text = self.sw.isOn ? @"AI control is on. A notification lets you turn it off from anywhere."
                                 : @"AI control is off. Your agent has to ask again.";
  [self refresh];
}

@end

static UIWindow *gWindow;

static void pb_ui_attach(int tries) {
  UIApplication *app = UIApplication.sharedApplication;
  UIWindowScene *scene = nil;
  if (app) {
    for (UIScene *s in app.connectedScenes)
      if ([s isKindOfClass:UIWindowScene.class]) { scene = (UIWindowScene *)s; break; }
  }
  if (!app || (!scene && tries < 20)) {
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.5 * NSEC_PER_SEC)), dispatch_get_main_queue(),
                   ^{ pb_ui_attach(tries + 1); });
    return;
  }
  gWindow = scene ? [[UIWindow alloc] initWithWindowScene:scene] : [[UIWindow alloc] initWithFrame:UIScreen.mainScreen.bounds];
  gWindow.windowLevel = UIWindowLevelNormal + 5;
  gWindow.rootViewController = [PBStatusVC new];
  gWindow.overrideUserInterfaceStyle = UIUserInterfaceStyleDark;
  [gWindow makeKeyAndVisible];
}

void pb_ui_start(void) {
  dispatch_async(dispatch_get_main_queue(), ^{ pb_ui_attach(0); });
}

// ---- open another app (the automation engine) ----------------------------
static void pb_try_open(NSString *u, int tries) {
  UIApplication *app = UIApplication.sharedApplication;
  if (app.applicationState != UIApplicationStateActive) {
    if (tries < 60)
      dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.25 * NSEC_PER_SEC)), dispatch_get_main_queue(),
                     ^{ pb_try_open(u, tries + 1); });
    else pb_notify_log("engine: Inkbox Remote isn't in front, can't open the engine");
    return;
  }
  [app openURL:[NSURL URLWithString:u] options:@{} completionHandler:^(BOOL ok) {
    pb_notify_log(ok ? "engine: opened" : "engine: couldn't open (is Inkbox Engine installed?)");
  }];
}

void pb_open_url(const char *url) {
  NSString *u = [NSString stringWithUTF8String:url];
  dispatch_async(dispatch_get_main_queue(), ^{ pb_try_open(u, 0); });
}
