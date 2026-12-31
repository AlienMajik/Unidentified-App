package com.alienmajik.unidentified

import android.location.Location
import android.telephony.CellInfo
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

@RunWith(RobolectricTestRunner::class)
class CellReadingsTest {
    @Test fun `an LTE cell keeps its identity, channel, bandwidth and level`() {
        val o = CellReadings.of(lte(12345))!!
        assertEquals("""{"tech":"4G","cid":12345,"lac":100,"pci":7,"arfcn":1300,"mcc":"262","mnc":"01","bw":20,"rssi":-90}""", o.toString())
    }
    @Test fun `a 36-bit NR cell id survives`() = assertEquals(68719476735L, CellReadings.of(nr(68719476735L))!!.getLong("cid"))
    @Test fun `unavailable values are left out, not sent as 2147483647`() {
        val o = CellReadings.of(lte(NA, tac = NA, rsrp = NA, mcc = null, mnc = null, bw = NA))!!
        assertEquals("""{"tech":"4G","pci":7,"arfcn":1300}""", o.toString()); assertFalse(CellReadings.complete(o))
        assertEquals(listOf("tech"), CellReadings.of(nr(Long.MAX_VALUE, tac = NA, rsrp = NA))!!.keys().asSequence().toList() - listOf("pci", "arfcn", "mcc", "mnc"))
        assertFalse(CellReadings.of(gsm(1))!!.has("pci"))
    }
    @Test fun `a bandwidth of zero is unknown, not a narrow channel`() = assertFalse(CellReadings.of(lte(1, bw = 0))!!.has("bw"))
    @Test fun `minus one as cell id is unknown`() = assertFalse(CellReadings.of(lte(-1))!!.has("cid"))
    @Test fun `a second carrier is not a serving cell`() {
        assertTrue(CellReadings.serving(lte(1))); assertFalse(CellReadings.serving(lte(1, reg = false)))
        assertFalse(CellReadings.serving(lte(1, status = CellInfo.CONNECTION_SECONDARY_SERVING))); assertTrue(CellReadings.serving(lte(1, status = CellInfo.CONNECTION_UNKNOWN)))
    }
    @Test fun `stamp is milliseconds since boot`() = assertEquals(7000L, CellReadings.stamp(lte(1, at = 7_000_000_000)))

    private fun fix(prov: String, sec: Int, acc: Float) = Location(prov).apply { elapsedRealtimeNanos = sec * 1_000_000_000L; accuracy = acc }
    @Test fun `a coarse network position does not push out a fresh satellite fix`() {
        val gps = fix("gps", 100, 5f)
        assertTrue(CellReadings.better(null, gps))
        assertFalse(CellReadings.better(gps, fix("network", 103, 800f)))
        assertTrue("the satellite fix is lost by now", CellReadings.better(gps, fix("network", 121, 800f)))
        assertTrue("same provider", CellReadings.better(gps, fix("gps", 103, 30f)))
        assertTrue("more accurate", CellReadings.better(fix("network", 100, 800f), fix("gps", 101, 20f)))
        assertFalse("older", CellReadings.better(gps, fix("gps", 99, 1f)))
    }
}
