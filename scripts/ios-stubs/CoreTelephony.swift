// Stand-in for the part of Core Telephony the app uses (see UIKit.swift for the `//@` marks).
import Foundation

//@ coretelephony/cttelephonynetworkinfo
open class CTTelephonyNetworkInfo: NSObject {
    /// What the tests pretend the SIMs are registered on.
    nonisolated(unsafe) public static var stubTechnologies: [String: String]?
    //@ coretelephony/cttelephonynetworkinfo/servicecurrentradioaccesstechnology
    open var serviceCurrentRadioAccessTechnology: [String: String]? { return CTTelephonyNetworkInfo.stubTechnologies }
    //@ coretelephony/cttelephonynetworkinfo/dataserviceidentifier
    open var dataServiceIdentifier: String? { return CTTelephonyNetworkInfo.stubTechnologies?.keys.sorted().first }
}

extension NSNotification.Name {
    //@ foundation/nsnotification/name-swift.struct/ctserviceradioaccesstechnologydidchange
    public static let CTServiceRadioAccessTechnologyDidChange: NSNotification.Name = NSNotification.Name("CTServiceRadioAccessTechnologyDidChangeNotification")
}
