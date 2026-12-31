// Stand-in for the part of Audio Toolbox the app uses (see UIKit.swift for the `//@` marks).
//@ audiotoolbox/systemsoundid
public typealias SystemSoundID = UInt32
//@ audiotoolbox/ksystemsoundid_vibrate
public var kSystemSoundID_Vibrate: SystemSoundID { return 0xFFF }
//@ audiotoolbox/audioservicesplaysystemsound(_:)
public func AudioServicesPlaySystemSound(_ inSystemSoundID: SystemSoundID) {}
