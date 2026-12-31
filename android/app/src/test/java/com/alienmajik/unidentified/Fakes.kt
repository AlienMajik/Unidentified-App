package com.alienmajik.unidentified

import android.content.Context
import android.os.SystemClock
import android.telephony.*
import org.json.JSONObject
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.robolectric.shadow.api.Shadow
import org.robolectric.shadows.*
import java.util.concurrent.Executor

/** Cells for the tests. All identities are made up (PLMN 262-01 / 262-02). */
internal const val NA = Int.MAX_VALUE
internal val app: Context get() = RuntimeEnvironment.getApplication()
internal val telephony get() = app.getSystemService(Context.TELEPHONY_SERVICE) as TelephonyManager
internal fun nowNanos() = SystemClock.elapsedRealtimeNanos()

internal fun lteId(ci: Int, tac: Int = 100, mcc: String? = "262", mnc: String? = "01", pci: Int = 7, bw: Int = 20000): CellIdentityLte =
    CellIdentityLteBuilder.newBuilder().setMcc(mcc).setMnc(mnc).setCi(ci).setTac(tac).setPci(pci).setEarfcn(1300).setBandwidth(bw).build()
internal fun lte(ci: Int, tac: Int = 100, rsrp: Int = -90, reg: Boolean = true, status: Int = if (reg) CellInfo.CONNECTION_PRIMARY_SERVING else CellInfo.CONNECTION_NONE, at: Long = nowNanos(), mcc: String? = "262", mnc: String? = "01", bw: Int = 20000): CellInfo =
    CellInfoLteBuilder.newBuilder().setRegistered(reg).setCellConnectionStatus(status).setTimeStampNanos(at).setCellIdentity(lteId(ci, tac, mcc, mnc, bw = bw))
        .setCellSignalStrength(CellSignalStrengthLteBuilder.newBuilder().setRsrp(rsrp).setRsrq(NA).setTimingAdvance(NA).build()).build()
internal fun nr(nci: Long, tac: Int = 200, rsrp: Int = -95, reg: Boolean = true, status: Int = CellInfo.CONNECTION_PRIMARY_SERVING, at: Long = nowNanos()): CellInfo =
    CellInfoNrBuilder.newBuilder().setRegistered(reg).setCellConnectionStatus(status).setTimeStampNanos(at)
        .setCellIdentity(CellIdentityNrBuilder.newBuilder().setMcc("262").setMnc("01").setNci(nci).setTac(tac).setPci(8).setNrarfcn(640000).build())
        .setCellSignalStrength(CellSignalStrengthNrBuilder.newBuilder().setSsRsrp(rsrp).build()).build()
internal fun gsm(cid: Int, lac: Int = 50, reg: Boolean = true, at: Long = nowNanos(), mnc: String = "01"): CellInfo =
    CellInfoGsmBuilder.newBuilder().setRegistered(reg).setCellConnectionStatus(CellInfo.CONNECTION_PRIMARY_SERVING).setTimeStampNanos(at)
        .setCellIdentity(CellIdentityGsmBuilder.newBuilder().setMcc("262").setMnc(mnc).setCid(cid).setLac(lac).setArfcn(20).setBsic(NA).build())
        .setCellSignalStrength(CellSignalStrengthGsmBuilder.newBuilder().setRssi(-80).build()).build()

/** Robolectric keeps one modem answer for all SIMs; here every subscription has its own, and may fail. */
@Implements(TelephonyManager::class)
class SimTelephony : ShadowTelephonyManager() {
    /** What the modem says when asked; null = it answers with an error. */
    var cells: List<CellInfo>? = emptyList()
    @Implementation(minSdk = 29)
    override fun requestCellInfoUpdate(executor: Executor, callback: Any) { val now = cells; val cb = callback as TelephonyManager.CellInfoCallback
        executor.execute { if (now != null) cb.onCellInfo(now) else cb.onError(TelephonyManager.CellInfoCallback.ERROR_MODEM_ERROR, null) } }
}

/** SIMs in use: slot = position, subscription id = the number given. Returns the telephony manager of each. */
internal fun sims(vararg subs: Int): List<SimTelephony> {
    val sm = app.getSystemService(Context.TELEPHONY_SUBSCRIPTION_SERVICE) as SubscriptionManager
    shadowOf(sm).setActiveSubscriptionInfos(*subs.mapIndexed { i, id -> ShadowSubscriptionManager.SubscriptionInfoBuilder.newBuilder().setId(id).setSimSlotIndex(i).buildSubscriptionInfo() }.toTypedArray())
    shadowOf(telephony).setActiveModemCount(maxOf(2, subs.size))
    return subs.map { id ->
        val own = Shadow.newInstanceOf(TelephonyManager::class.java)
        shadowOf(telephony).setTelephonyManagerForSubscriptionId(id, own); Shadow.extract(own)
    }
}

/** A service state with one packet-domain registration. The builder is not public API, hence the reflection. */
internal fun serviceState(id: CellIdentity?, registered: Boolean, cause: Int = 0): ServiceState {
    val b = Class.forName("android.telephony.NetworkRegistrationInfo\$Builder"); val o = b.getConstructor().newInstance()
    fun set(n: String, t: Class<*>, v: Any?) = b.getMethod(n, t).invoke(o, v)
    set("setDomain", Int::class.java, NetworkRegistrationInfo.DOMAIN_PS); set("setTransportType", Int::class.java, AccessNetworkConstants.TRANSPORT_TYPE_WWAN)
    set("setRegistrationState", Int::class.java, if (registered) 1 else 3); set("setRejectCause", Int::class.java, cause); set("setCellIdentity", CellIdentity::class.java, id)
    val nri = b.getMethod("build").invoke(o)
    return ServiceState().also { ServiceState::class.java.getMethod("addNetworkRegistrationInfo", NetworkRegistrationInfo::class.java).invoke(it, nri) }
}

internal fun JSONObject.cell() = "${optString("tech")} ${CellReadings.key(this)}"
