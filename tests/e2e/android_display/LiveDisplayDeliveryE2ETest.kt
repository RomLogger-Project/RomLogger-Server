package io.github.zawa356.romlogger.core.remote.display

import io.github.zawa356.romlogger.core.acquisition.LoggerState
import io.github.zawa356.romlogger.core.config.display.BuiltInDisplayPresets
import io.github.zawa356.romlogger.core.remote.PollOutcome
import io.github.zawa356.romlogger.core.sync.OkHttpAgentApi
import io.github.zawa356.romlogger.core.testutil.JdbcSqlDriver
import io.github.zawa356.romlogger.core.util.UuidGenerator
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.io.File
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs

/**
 * The app's real receiver and HTTP client against the real Server API on PostgreSQL.
 * Copied into an Android checkout by run.sh; the vehicle speed is synthetic, no phone or ECU.
 */
class LiveDisplayDeliveryE2ETest {
    private val peer = ProcessBuilder(System.getenv("DISPLAY_E2E_PEER").split(" "))
        .redirectError(ProcessBuilder.Redirect.INHERIT).start()
    private val input = peer.inputStream.bufferedReader()
    private val output = peer.outputStream.bufferedWriter()
    private fun read() = Json.parseToJsonElement(input.readLine() ?: error("peer ended")).jsonObject
    private val hello = read()
    private fun JsonObject.s(k: String): String? = this[k]?.takeIf { it !is JsonNull }?.jsonPrimitive?.contentOrNull
    private fun send(cmd: String, args: String = "{}"): JsonObject {
        output.write("""{"do":"$cmd","args":$args}"""); output.newLine(); output.flush(); return read()
    }

    private val dbFile = File.createTempFile("display-e2e", ".db").also { it.deleteOnExit() }
    private val drivers = mutableListOf<JdbcSqlDriver>()
    private var skewMs = 0L
    private var speed: Double? = 0.0
    private var permitted = true
    private var plan: String? = null
    private var selected = "standard"
    private var url: String? = hello.s("url")
    private val api = OkHttpAgentApi({ url }, { hello.s("token") })
    private var r = boot()

    /** A new receiver on the same database = the app was restarted. */
    private fun boot() = RemoteDisplayPresetReceiver(api, JdbcSqlDriver(dbFile.path).also { drivers += it },
        { System.currentTimeMillis() + skewMs }, UuidGenerator,
        DisplayReceiverHost({ hello.s("device_id") to hello.s("vehicle_id") }, { permitted }, { null }, { plan },
            { speedSnapshot(System.currentTimeMillis() + skewMs, ecuKmh = speed, state = LoggerState.LOGGING) },
            { selected }, { selected = it; true }))

    private fun drive(kmh: Double?) { speed = kmh; repeat(5) { skewMs += 1000; r.tick() } }
    private fun poll() = r.pollOnce()
    private fun ask(args: String): String {
        val a = send("ask", args)
        assertEquals("true", a.s("accepted"), a.toString())
        return a.s("display_request_id")!!
    }
    private fun outcome(id: String) = send("status", """{"display_request_id":"$id"}""")["request"]!!.jsonObject
        .let { it.s("outcome") to it.s("reason") }

    @AfterTest fun close() {
        output.close(); peer.waitFor(); drivers.forEach { it.close() }
    }

    @Test fun builtInAppliesWhileStopped() {
        drive(0.0)
        val id = ask("""{"preset_id":"engine"}""")
        poll()
        assertEquals("engine", selected)
        assertEquals("applied" to null, outcome(id))
        assertIs<PollOutcome.NoCommand>(poll())
    }

    @Test fun movingHoldsThenAppliesAfterRestart() {
        drive(40.0)
        val id = ask("""{"preset_id":"driving"}""")
        poll()
        assertEquals("held" to "vehicle_moving", outcome(id))
        assertEquals("standard", selected)
        r = boot(); drive(null); poll()
        assertEquals("standard", selected)
        drive(0.0); poll()
        assertEquals("driving", selected)
        assertEquals("applied" to null, outcome(id))
    }

    @Test fun customPresetsAndVersionsAreAccepted() {
        drive(0.0)
        val one = ask("""{"name":"合成 過給圧","widgets":[{"parameterId":"ecu.boost"},{"parameterId":"ecu.coolant_temp"},{"parameterId":"gnss.speed"}]}""")
        poll()
        assertEquals("applied" to null, outcome(one))
        assertEquals("remote.$one", selected)
        val two = ask("""{"name":"合成 ノック","widgets":[{"parameterId":"ecu.iam"}]}""")
        poll()
        assertEquals("applied" to null, outcome(two))
        assertEquals(2, r.displayed().version)
        // The same definition again is the same version, which is not a downgrade.
        val again = ask("""{"name":"合成 ノック","widgets":[{"parameterId":"ecu.iam"}]}""")
        poll()
        assertEquals("applied" to "already_active", outcome(again))
    }

    @Test fun resultSurvivesALostConnection() {
        drive(40.0)
        val id = ask("""{"preset_id":"engine"}""")
        poll()
        val real = url; url = "http://127.0.0.1:1"
        drive(0.0)
        assertEquals("engine", selected)
        assertIs<PollOutcome.ReportsPending>(poll())
        assertEquals("held" to "vehicle_moving", outcome(id))
        url = real; permitted = false; r = boot(); poll()
        assertEquals("applied" to null, outcome(id))
    }

    @Test fun withdrawnReplacedAndExpiredRequestsKeepTheDisplay() {
        drive(40.0)
        val first = ask("""{"preset_id":"engine"}"""); poll()
        val second = ask("""{"preset_id":"driving"}"""); poll()
        assertEquals("superseded" to "replaced_by_newer_request", outcome(first))
        assertEquals("held" to "vehicle_moving", outcome(second))
        send("cancel", """{"display_request_id":"$second"}""")
        poll(); drive(0.0); poll()
        assertEquals("standard", selected)
        drive(40.0)
        val third = ask("""{"preset_id":"engine","expires_in_seconds":60}"""); poll()
        skewMs += 61_000; drive(0.0); poll()
        assertEquals("expired" to "expired_while_held", outcome(third))
        assertEquals("standard", selected)
    }

    @Test fun permissionOffOnEitherSideShowsNothing() {
        drive(0.0)
        val id = ask("""{"preset_id":"engine"}""")
        permitted = false; poll()
        assertEquals("waiting_for_device" to null, outcome(id))
        permitted = true
        send("permit", """{"on":false}"""); poll()
        assertEquals("standard", selected)
        assertEquals("false", send("ask", """{"preset_id":"driving"}""").s("accepted"))
        send("permit", """{"on":true}"""); poll()
        assertEquals("engine", selected)
    }

    @Test fun linkedDisplayFollowsOnlyASuccessfulMeasurement() {
        drive(0.0)
        val p = send("measure", """{"params":["P8","P13"]}""").s("plan_revision_id")!!
        val id = ask("""{"preset_id":"driving","after_plan_revision_id":"$p"}""")
        poll()
        assertEquals("waiting_for_measurement" to null, outcome(id))
        send("run_plan", """{"ok":true}"""); plan = p; poll()
        assertEquals("driving", selected)
        assertEquals("applied" to null, outcome(id))
        val p2 = send("measure", """{"params":["P8"]}""").s("plan_revision_id")!!
        val id2 = ask("""{"preset_id":"engine","after_plan_revision_id":"$p2"}""")
        send("run_plan", """{"ok":false}"""); poll()
        assertEquals("cancelled" to "measurement_not_applied", outcome(id2))
        assertEquals("driving", selected)
        assertEquals(BuiltInDisplayPresets.byId("driving"), r.displayed())
    }
}
