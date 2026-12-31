package com.alienmajik.unidentified

import android.location.Location
import android.os.Build
import android.telephony.*
import org.json.JSONObject

/**
 * Turns Android's cell classes into the reading the page understands: {tech, mcc, mnc, lac, cid, pci, arfcn, bw, rssi, …}.
 * A value the phone does not know is left out. No state and no service, so src/test covers it.
 */
internal object CellReadings {
    /** CellInfo.UNAVAILABLE(_LONG) means "not reported", and so does a negative identity (old modems send -1). */
    private fun JSONObject.id(k: String, v: Long) { if (v >= 0 && v != Int.MAX_VALUE.toLong() && v != Long.MAX_VALUE) put(k, v) }
    private fun JSONObject.id(k: String, v: Int) = id(k, v.toLong())
    private fun JSONObject.level(k: String, v: Int) { if (v != Int.MAX_VALUE) put(k, v) }
    private fun JSONObject.plmn(mcc: String?, mnc: String?) { if (!mcc.isNullOrEmpty() && !mnc.isNullOrEmpty()) put("mcc", mcc).put("mnc", mnc) }
    /** Before Android 9 the codes are numbers: a leading zero of the MNC is lost, the page pads it to two digits again. */
    private fun JSONObject.plmn(mcc: Int, mnc: Int) { if (mcc in 1..999 && mnc in 0..999) plmn(mcc.toString().padStart(3, '0'), mnc.toString()) }

    private fun lte(id: CellIdentityLte) = JSONObject().put("tech", "4G").apply {
        id("cid", id.ci); id("lac", id.tac); id("pci", id.pci); id("arfcn", id.earfcn)
        if (Build.VERSION.SDK_INT >= 28) { plmn(id.mccString, id.mncString); if (id.bandwidth in 1 until Int.MAX_VALUE) put("bw", id.bandwidth / 1000.0) }
        else @Suppress("DEPRECATION") plmn(id.mcc, id.mnc)
    }
    private fun gsm(id: CellIdentityGsm) = JSONObject().put("tech", "2G").apply {
        id("cid", id.cid); id("lac", id.lac); id("pci", id.bsic); id("arfcn", id.arfcn)
        if (Build.VERSION.SDK_INT >= 28) plmn(id.mccString, id.mncString) else @Suppress("DEPRECATION") plmn(id.mcc, id.mnc)
    }
    private fun wcdma(id: CellIdentityWcdma) = JSONObject().put("tech", "3G").apply {
        id("cid", id.cid); id("lac", id.lac); id("pci", id.psc); id("arfcn", id.uarfcn)
        if (Build.VERSION.SDK_INT >= 28) plmn(id.mccString, id.mncString) else @Suppress("DEPRECATION") plmn(id.mcc, id.mnc)
    }
    @androidx.annotation.RequiresApi(29)
    private fun nr(id: CellIdentityNr) = JSONObject().put("tech", "5G").apply {
        id("cid", id.nci); id("lac", id.tac); id("pci", id.pci); id("arfcn", id.nrarfcn); plmn(id.mccString, id.mncString)
    }

    /** The cell named in a service-state change; null for a technology the page does not know (CDMA, TD-SCDMA). */
    @androidx.annotation.RequiresApi(29)
    fun of(id: CellIdentity?): JSONObject? = when (id) {
        is CellIdentityNr -> nr(id)
        is CellIdentityLte -> lte(id)
        is CellIdentityWcdma -> wcdma(id)
        is CellIdentityGsm -> gsm(id)
        else -> null
    }

    /** One measured cell, serving or neighbour. */
    fun of(ci: CellInfo): JSONObject? = when {
        ci is CellInfoLte -> lte(ci.cellIdentity).apply {
            val ss = ci.cellSignalStrength
            if (Build.VERSION.SDK_INT >= 26) { level("rssi", ss.rsrp); level("rsrq", ss.rsrq) } else level("rssi", ss.dbm)
            id("ta", ss.timingAdvance)
        }
        ci is CellInfoGsm -> gsm(ci.cellIdentity).apply { level("rssi", ci.cellSignalStrength.dbm) }
        ci is CellInfoWcdma -> wcdma(ci.cellIdentity).apply { level("rssi", ci.cellSignalStrength.dbm) }
        Build.VERSION.SDK_INT >= 29 && ci is CellInfoNr -> nr(ci.cellIdentity as CellIdentityNr).apply { level("rssi", (ci.cellSignalStrength as CellSignalStrengthNr).ssRsrp) }
        else -> null
    }

    /** The cells a phone is camped on. The second carrier of a connection (aggregation, 5G on an LTE anchor) is not a cell of its own. */
    fun serving(ci: CellInfo): Boolean = ci.isRegistered && !(Build.VERSION.SDK_INT >= 28 && ci.cellConnectionStatus == CellInfo.CONNECTION_SECONDARY_SERVING)

    /** When the modem delivered this cell, in milliseconds since boot. */
    fun stamp(ci: CellInfo): Long = if (Build.VERSION.SDK_INT >= 30) ci.timestampMillis else @Suppress("DEPRECATION") ci.timeStamp / 1_000_000

    fun key(o: JSONObject) = "${o.optString("mcc")}-${o.optString("mnc")}-${o.optString("lac")}-${o.optString("cid")}"
    fun complete(o: JSONObject) = o.has("cid") && o.has("lac") && o.has("mcc")

    /**
     * Should [new] replace [old]? The network provider answers every few seconds with a circle of some hundred metres:
     * it must not push out a satellite fix that is only a moment older.
     */
    fun better(old: Location?, new: Location): Boolean {
        if (old == null) return true
        val dt = (new.elapsedRealtimeNanos - old.elapsedRealtimeNanos) / 1_000_000
        if (dt < 0) return false
        return dt > 20_000 || new.provider == old.provider || !old.hasAccuracy() || new.hasAccuracy() && new.accuracy <= old.accuracy
    }
}
