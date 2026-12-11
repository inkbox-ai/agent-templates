// Keeps Inkbox Remote running in the background so it can hold the tunnel and
// post approval notifications while AI control is OFF.
//  1. Location updates (low accuracy): survive phone/voice calls, which is
//     exactly when the agent is used (e.g. a voice call with it).
//  2. Silent audio, mixed with other audio: backup if location isn't allowed.
//     A call interrupts it, so on its own it isn't enough.
#import <AVFoundation/AVFoundation.h>
#import <CoreLocation/CoreLocation.h>

extern void pb_notify_log(const char *msg);

static AVAudioEngine *gEngine;
static AVAudioPlayerNode *gPlayer;
static AVAudioPCMBuffer *gSilence;

static void pb_keepalive_play(void) {
  NSError *e = nil;
  AVAudioSession *s = AVAudioSession.sharedInstance;
  [s setCategory:AVAudioSessionCategoryPlayback withOptions:AVAudioSessionCategoryOptionMixWithOthers error:&e];
  [s setActive:YES error:&e];
  if (!gEngine) {
    gEngine = [AVAudioEngine new];
    gPlayer = [AVAudioPlayerNode new];
    [gEngine attachNode:gPlayer];
    AVAudioFormat *f = [[AVAudioFormat alloc] initStandardFormatWithSampleRate:44100 channels:1];
    [gEngine connect:gPlayer to:gEngine.mainMixerNode format:f];
    gSilence = [[AVAudioPCMBuffer alloc] initWithPCMFormat:f frameCapacity:44100];
    gSilence.frameLength = 44100;
    memset(gSilence.floatChannelData[0], 0, 44100 * sizeof(float));
  }
  if (!gEngine.isRunning && ![gEngine startAndReturnError:&e]) {
    pb_notify_log([[NSString stringWithFormat:@"keepalive: audio failed: %@", e] UTF8String]);
    return;
  }
  [gPlayer scheduleBuffer:gSilence atTime:nil options:AVAudioPlayerNodeBufferLoops completionHandler:nil];
  [gPlayer play];
  pb_notify_log("keepalive: on");
}

@interface PBLocKeeper : NSObject <CLLocationManagerDelegate>
@end
static CLLocationManager *gLoc;
static PBLocKeeper *gLocKeeper;
static BOOL gLocOn;

static CLAuthorizationStatus pb_loc_status(void) {
  if (@available(iOS 14.0, *)) return gLoc.authorizationStatus;
  return [CLLocationManager authorizationStatus];
}

static void pb_loc_apply(void) {
  CLAuthorizationStatus s = pb_loc_status();
  if (s == kCLAuthorizationStatusAuthorizedWhenInUse || s == kCLAuthorizationStatusAuthorizedAlways) {
    if (gLocOn) return;
    gLoc.allowsBackgroundLocationUpdates = YES;
    gLoc.pausesLocationUpdatesAutomatically = NO;
    if (@available(iOS 11.0, *)) gLoc.showsBackgroundLocationIndicator = YES;
    gLoc.desiredAccuracy = kCLLocationAccuracyKilometer;
    gLoc.distanceFilter = 1000;
    [gLoc startUpdatingLocation];
    gLocOn = YES;
    pb_notify_log("keepalive: location on (survives calls)");
  } else if (s == kCLAuthorizationStatusNotDetermined) {
    pb_notify_log("keepalive: asking for location permission");
    [gLoc requestWhenInUseAuthorization];
  } else {
    pb_notify_log("keepalive: location NOT allowed; calls will pause Inkbox Remote");
  }
}

@implementation PBLocKeeper
- (void)locationManagerDidChangeAuthorization:(CLLocationManager *)m { pb_loc_apply(); }
- (void)locationManager:(CLLocationManager *)m didChangeAuthorizationStatus:(CLAuthorizationStatus)s { pb_loc_apply(); }
- (void)locationManager:(CLLocationManager *)m didUpdateLocations:(NSArray<CLLocation *> *)l {}
- (void)locationManager:(CLLocationManager *)m didFailWithError:(NSError *)e {}
@end

void pb_keepalive_start(void) {
  // location: ask once the app is up and in front (iOS ignores earlier asks)
  dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(2.5 * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
    gLoc = [CLLocationManager new];
    gLocKeeper = [PBLocKeeper new];
    gLoc.delegate = gLocKeeper;
    pb_loc_apply();
    // iOS drops a permission ask made while the app isn't in front: ask again
    // whenever Inkbox Remote comes to the front, until it's decided.
    [NSNotificationCenter.defaultCenter addObserverForName:@"UIApplicationDidBecomeActiveNotification" object:nil
                                                     queue:NSOperationQueue.mainQueue
                                                usingBlock:^(NSNotification *n) { pb_loc_apply(); }];
  });
  dispatch_async(dispatch_get_main_queue(), ^{
    pb_keepalive_play();
    NSNotificationCenter *nc = NSNotificationCenter.defaultCenter;
    // calls, Siri, other apps: start again when they end
    [nc addObserverForName:AVAudioSessionInterruptionNotification object:nil queue:NSOperationQueue.mainQueue
                usingBlock:^(NSNotification *n) {
      if ([n.userInfo[AVAudioSessionInterruptionTypeKey] unsignedIntegerValue] == AVAudioSessionInterruptionTypeBegan) {
        pb_notify_log("keepalive: audio interrupted (call?)");
      } else {
        [gPlayer stop];
        pb_keepalive_play();
      }
    }];
    [nc addObserverForName:AVAudioEngineConfigurationChangeNotification object:nil queue:NSOperationQueue.mainQueue
                usingBlock:^(NSNotification *n) {
      [gPlayer stop];
      pb_keepalive_play();
    }];
    [nc addObserverForName:AVAudioSessionMediaServicesWereResetNotification object:nil queue:NSOperationQueue.mainQueue
                usingBlock:^(NSNotification *n) {
      gEngine = nil;
      pb_keepalive_play();
    }];
  });
}
