// Stand-in for the part of Core Location the app uses (see UIKit.swift for the `//@` marks). It also records what was
// asked of it, so scripts/ios-stubs/tests.swift can play the authorisation prompts and location events.
import Foundation

//@ corelocation/cllocationdegrees
public typealias CLLocationDegrees = Double
//@ corelocation/cllocationaccuracy
public typealias CLLocationAccuracy = Double

//@ corelocation/cllocationcoordinate2d
public struct CLLocationCoordinate2D {
    //@ corelocation/cllocationcoordinate2d/latitude
    public var latitude: CLLocationDegrees
    //@ corelocation/cllocationcoordinate2d/longitude
    public var longitude: CLLocationDegrees
}

//@ corelocation/cllocation
open class CLLocation: NSObject {
    let stub: (Double, Double, Double, Date)
    /// Test constructor; Apple's initialisers are not used by the app.
    public init(stub latitude: Double, _ longitude: Double, accuracy: Double, at time: Date) { stub = (latitude, longitude, accuracy, time) }
    //@ corelocation/cllocation/coordinate
    open var coordinate: CLLocationCoordinate2D { return CLLocationCoordinate2D(latitude: stub.0, longitude: stub.1) }
    //@ corelocation/cllocation/horizontalaccuracy
    open var horizontalAccuracy: CLLocationAccuracy { return stub.2 }
    //@ corelocation/cllocation/timestamp
    open var timestamp: Date { return stub.3 }
}

//@ corelocation/clauthorizationstatus
public enum CLAuthorizationStatus: Int32, Sendable {
    //@ corelocation/clauthorizationstatus/notdetermined
    case notDetermined
    //@ corelocation/clauthorizationstatus/restricted
    case restricted
    //@ corelocation/clauthorizationstatus/denied
    case denied
    //@ corelocation/clauthorizationstatus/authorizedalways
    case authorizedAlways
    //@ corelocation/clauthorizationstatus/authorizedwheninuse
    case authorizedWhenInUse
}

//@ corelocation/cllocationmanagerdelegate
public protocol CLLocationManagerDelegate: NSObjectProtocol {
    //@ corelocation/cllocationmanagerdelegate/locationmanagerdidchangeauthorization(_:)
    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager)
    //@ corelocation/cllocationmanagerdelegate/locationmanager(_:didupdatelocations:)
    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation])
    //@ corelocation/cllocationmanagerdelegate/locationmanager(_:didfailwitherror:)
    func locationManager(_ manager: CLLocationManager, didFailWithError error: any Error)
}

//@ corelocation/cllocationmanager
open class CLLocationManager: NSObject {
    nonisolated(unsafe) public static var stubStatus = CLAuthorizationStatus.notDetermined
    nonisolated(unsafe) public static var stubCalls: [String] = []
    nonisolated(unsafe) public static weak var stubLast: CLLocationManager?
    public override init() { super.init(); CLLocationManager.stubLast = self }
    //@ corelocation/cllocationmanager/delegate
    open weak var delegate: (any CLLocationManagerDelegate)?
    //@ corelocation/cllocationmanager/authorizationstatus-swift.property
    open var authorizationStatus: CLAuthorizationStatus { return CLLocationManager.stubStatus }
    //@ corelocation/cllocationmanager/pauseslocationupdatesautomatically
    open var pausesLocationUpdatesAutomatically: Bool = true
    //@ corelocation/cllocationmanager/allowsbackgroundlocationupdates
    open var allowsBackgroundLocationUpdates: Bool = false
    //@ corelocation/cllocationmanager/requestwheninuseauthorization()
    open func requestWhenInUseAuthorization() { CLLocationManager.stubCalls.append("whenInUse") }
    //@ corelocation/cllocationmanager/requestalwaysauthorization()
    open func requestAlwaysAuthorization() { CLLocationManager.stubCalls.append("always") }
    //@ corelocation/cllocationmanager/startmonitoringsignificantlocationchanges()
    open func startMonitoringSignificantLocationChanges() { CLLocationManager.stubCalls.append("start") }
    //@ corelocation/cllocationmanager/stopmonitoringsignificantlocationchanges()
    open func stopMonitoringSignificantLocationChanges() { CLLocationManager.stubCalls.append("stop") }
}
