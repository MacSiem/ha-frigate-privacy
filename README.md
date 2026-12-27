# Frigate Privacy

> **Per-camera controls:** Frigate Privacy can block its panel player, pause Frigate recordings, use Frigate Camera Off where supported and, on Frigate 0.17 or newer, [remove the camera's go2rtc restream](#go2rtc-restream-cut-frigate-017) so new viewers cannot connect. Clients that are already connected keep receiving until they disconnect. The latest snapshot or the camera’s own feed can remain available. On a supported Home Assistant installation, [stopping the whole Frigate add-on](#stop-frigate-completely-hard-stop) also stops its bundled go2rtc for all cameras.

![Frigate Privacy — pause Frigate camera channels on demand or on a schedule](banner.png)


<!-- marketing-gallery -->
<p align="center">
  <a href="docs/screenshots/marketing/showcase-01.jpg"><img src="docs/screenshots/marketing/showcase-01-800.jpg" alt="Pause a camera in one tap" width="400"></a>
  <a href="docs/screenshots/marketing/showcase-02.jpg"><img src="docs/screenshots/marketing/showcase-02-800.jpg" alt="Privacy on a schedule" width="400"></a><br>
  <a href="docs/screenshots/marketing/showcase-03.jpg"><img src="docs/screenshots/marketing/showcase-03-800.jpg" alt="See every privacy window" width="400"></a>
  <a href="docs/screenshots/marketing/showcase-04.jpg"><img src="docs/screenshots/marketing/showcase-04-800.jpg" alt="Buttons, alerts and automations" width="400"></a>
</p>
<!-- /marketing-gallery -->

Pause and resume Frigate camera detection and recordings on a schedule or on demand.
The Home Assistant integration does the work: schedules, timers and the recovery after a
restart run in Home Assistant, not in the browser. The bundled card is for administrators.
An administrator can also let household members turn camera privacy on and off (off by default,
see [For household members](#for-household-members-non-admin)).

[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2025.2+-blue.svg?logo=homeassistant)](https://www.home-assistant.io/) [![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE) [![Version](https://img.shields.io/github/v/release/MacSiem/ha-frigate-privacy)](https://github.com/MacSiem/ha-frigate-privacy/releases)

## How it works

After you install the integration with HACS, restart Home Assistant and add Frigate Privacy through Settings → Devices & services. Open its built-in Frigate Privacy panel; Frigate cameras are discovered
from existing Home Assistant entities. No YAML helper or browser automation is
created.

1. **Auto-discovery.** The integration finds Frigate cameras from the
   `switch.<cam>_detect` / `switch.<cam>_recordings` entities the Frigate
   integration already creates, and verifies every target against Home
   Assistant's Entity Registry (`platform: frigate`) before control.
2. **Pause / resume.** Pausing records its intent first, turns off only the selected
   scope, and verifies the reported state. Resume re-enables only targets that this
   integration successfully changed; pre-existing manual-off targets remain off.
   **Frigate processing** also uses official [Frigate Camera Off](https://docs.frigate.video/configuration/live/#camera-state) where supported. Off pauses Frigate's ffmpeg processing, recording and detection, and blanks its Live dashboard. The integration checks the HA entity state before reporting the result. Camera Off alone leaves the [go2rtc restream available](https://docs.frigate.video/configuration/live/#restream-behavior); on Frigate 0.17 or newer Frigate Privacy also [removes the restream](#go2rtc-restream-cut-frigate-017) for the paused camera. The card shows a best-effort count of related configured streams or unknown; it does not display aliases, URLs or credentials.
3. **Privacy schedules.** Recurring windows apply **Frigate processing** to the chosen cameras or [Frigate camera groups](https://docs.frigate.video/configuration/reference) — or, with nothing chosen, to all discovered cameras. They block this panel's player and pause supported Frigate functions, including recording. Overlapping windows keep privacy active until the last window ends. Schedules are stored in Home Assistant and survive restarts.
4. **Truthful fail-safe state.** The persisted state machine uses
   `pausing`, `paused`, `resuming`, `partial`, `error`, and verified terminal
   `active`. Missing/unavailable
   targets, service failures, or readback mismatches never become a false success.
   Uncertain state stays visible for an administrator to review and retry safely.
   For every part of a camera the last command given in Home Assistant wins, whether a
   person or Frigate Privacy sent it. What Frigate carries out later than that is only
   late and is corrected. One exception: an administrator's own request does not change
   privacy that is already on for only some functions.
   If a managed target is re-enabled outside the integration, that change is treated
   as a manual override: that target stays on, every other target of the pause returns
   to its state before the pause (what the pause turned off is turned on again, what was
   already off stays off). The record becomes terminal and the card stops claiming
   privacy is enforced.
5. **Entities for automations.** Each camera gets
   `binary_sensor.<camera>_privacy_active` (an active privacy record exists),
   `binary_sensor.<camera>_privacy_enforced` (on only while paused and every
   controlled target is confirmed), `sensor.<camera>_privacy_state` and
   `select.<camera>_privacy_scope`. See [Entities for automations](#entities-for-automations).

### Quick timers and extension

Choose **15 min**, **30 min** or **1 h** directly under a camera. The action applies
only to that camera and uses the current scope selection; the tile shows its
confirmed result and backend deadline. **⋯** opens the full duration controls.
During a finite manual pause, **+15 min** adds time without changing its scope,
original channel states or restoration evidence. It does not retry failed targets.
After privacy could not be turned off the button is not shown: turn privacy off once more.
While privacy is ending the button waits. The `extend_privacy` action, or the button on another
device, then keeps privacy on: everything goes off again, and if the old end time has passed,
the new time counts from now.
Schedule-owned windows and indefinite pauses cannot be extended with this action.
**Resume** opens a confirmation naming the affected cameras and explaining that
privacy will end. The card then checks the backend result and fresh state.

**Po polsku:** wybierz 15 min, 30 min albo 1 h przy kamerze. „+15 min” wydłuża
jej bieżącą pauzę bez zmiany zakresu. Nie ma go, gdy prywatności nie udało się wyłączyć. „Wznów” wymaga potwierdzenia nazw kamer
i zakończenia prywatności. Termin i wynik pozostają widoczne pod kamerą.

**Privacy for all** at the top of the card (also in compact mode) pauses every
camera shown by the card with one tap: **15 min**, **30 min** or **1 h**, always with
the Frigate processing scope. Cameras that are already private keep their current
timer. **Resume all** asks for confirmation first.

**Po polsku:** „Prywatność wszystkich” u góry karty (także w widoku kompaktowym)
jednym dotknięciem włącza prywatność wszystkich widocznych kamer na 15 min, 30 min
lub 1 h, zawsze w zakresie „Przetwarzanie we Frigate”. Kamery już objęte
prywatnością zachowują swój czas. „Wznów wszystkie” wymaga potwierdzenia.

### What is automatic vs. manual

| Automatic | Manual (optional) |
|---|---|
| Discovering Frigate cameras | Pressing pause / resume in the card |
| Auto-resume after a timed pause | Creating privacy schedules |
| Fail-safe checks before resume | Choosing a supported privacy scope per camera |
| Per-camera `*_privacy_active` sensor | — |

> **Administrators only, with one exception:** the camera list, schedules and history can
> reveal household routines, so the card's data and controls need a Home Assistant
> administrator account. The exception is the household option, which is off by default. When an
> administrator turns it on, household members see a shorter camera list with the privacy state
> and can turn privacy on and off. They never see schedules, history, evidence or settings.

A manual pause extended by a schedule retains its original requested scope. The camera tile identifies the extension and exposes per-target evidence; its original timer alone does not describe schedule coverage.

### Privacy scopes

The **Live view in Frigate Privacy** scope closes and blocks this tool’s player for the selected cameras until resume or expiry. It leaves recording and detection unchanged. Its state is stored in Home Assistant and survives restarts. It does not stop go2rtc or clients outside this tool. Only **Frigate processing** and **Frigate Camera Off** remove the go2rtc restream (Frigate 0.17 or newer); every other scope leaves it running. A pause does **not** block: clients already connected to the restream; camera entities in Home Assistant used directly (dashboards, other integrations); or the Frigate panel and its own Live view (except where Frigate Camera Off blanks it). The panel's native camera preview can optionally play sound; that sound is blocked together with the preview, but not at the restream.

To combine live view with selected features, use Home Assistant's **Developer Tools → Actions** and select multiple entries in the `features` field of the `pause_camera` action (for example, live view and recordings). The panel also offers a checkbox to pause its live view together with an individually supported feature or recording scope.

**Po polsku:** W panelu można wybrać jedną kamerę, kilka albo wszystkie. **Podgląd w Frigate Privacy** blokuje odtwarzacz w tym panelu. **Same nagrania** wstrzymują zapis we Frigate. **Kamera wyłączona we Frigate** zatrzymuje nagrywanie i detekcję oraz wygasza podgląd we Frigate, jeśli kamera obsługuje tę funkcję. Harmonogram stosuje zakres **Przetwarzanie we Frigate** do wybranych kamer lub grup kamer Frigate (bez wyboru: do wszystkich) i przetrwa restart HA. Zakresy **Przetwarzanie we Frigate** i **Kamera wyłączona we Frigate** usuwają też restream go2rtc kamery (Frigate 0.17 lub nowszy); klienci połączeni wcześniej mogą odbierać obraz do rozłączenia.

Aby połączyć podgląd z wybranymi funkcjami, w **Narzędzia deweloperskie → Akcje** wybierz wiele pozycji pola `features` akcji `pause_camera`, np. podgląd i nagrania. Panel oferuje też pole do wstrzymania podglądu razem z obsługiwaną pojedynczą funkcją lub zakresem nagrywania.

| Scope | Targets requested off |
|---|---|
| Live view in Frigate Privacy (`live_view`) | This tool’s player only; no Frigate controls changed |
| Frigate processing (`all`) | Camera, when controllable, recognized Frigate switches and the supported [extra Frigate channels](#extra-frigate-channels) |
| Recording (`main`) | Recording and snapshot switches |
| Detection (`sub`) | Detection, motion and audio-detection switches |
| Recordings only (`recordings`) | Recording switch |
| Snapshots (`snapshots`) | Snapshot switch |
| Object detection (`detect`) | Detection switch |
| Motion (`motion`) | Motion switch |
| Sound detection (`audio_detection`) | Sound-detection switch (including its legacy audio identity) |
| Review alerts (`review_alerts`) | Review-alert switch |
| Review detections (`review_detections`) | Review-detection switch |
| Frigate Camera Off (`camera`) | Official Frigate Camera Off where supported, plus this panel’s player |

Recording and Detection retain their existing grouped meanings and leave other
channels running. Individual scopes depend on the discovered features of each
camera. In the card, an individual scope is available for a selection only if all
selected cameras support it. If a selected scope becomes unavailable, it stays
selected and pause is blocked until the cameras or scope are explicitly changed.
A request with no matching target is not a confirmed privacy pause; check the
operation result and per-target evidence.

Frigate processing and Frigate Camera Off pause Frigate processing and, on Frigate 0.17
or newer, remove the camera's go2rtc restream for new clients (details below). Clients
that are already connected keep receiving until they disconnect. A camera without working HA turn-on/turn-off actions can also
keep streaming in Frigate processing scope. Check the video and per-target evidence rather
than assuming that the live feed or physical camera is off.

### go2rtc restream cut (Frigate 0.17+)

With **Frigate processing** (`all`) or **Frigate Camera Off** (`camera`), Frigate Privacy
also removes the camera's root go2rtc stream through Frigate's own API
(`DELETE /api/go2rtc/streams/<name>`, Frigate 0.17 or newer) and puts it back on resume
(`PUT /api/go2rtc/streams/<name>`). It uses the client of the Frigate integration; it does
not change any other part of the home, Frigate's config file or the camera.

**What it blocks:** new RTSP, WebRTC and MSE viewers of that camera, including streams
derived from it (for example `<camera>_opus`), Home Assistant's camera stream and the
Frigate Live view. Frigate's own recording input is stopped by Camera Off first.

**What it does not block:**

- Clients that were connected before the pause keep receiving until they disconnect
  (go2rtc does not end existing sessions). The card shows how many were open.
- A stream that cannot be cut and restored safely while others of the same camera can
  (the card says "Picture only partly cut").
- The camera's own app, cloud or RTSP server.
- While privacy is on, a Frigate or go2rtc restart makes go2rtc load its config again,
  so the stream comes back. Frigate Privacy removes it again when Frigate reports online
  and checks every 30 seconds; there can be a gap of up to about 30 seconds.
- Frigate older than 0.17, a Frigate integration that has no administrator role in
  Frigate, or a stream source that cannot be restored safely (several sources, `exec:`,
  `echo:`, `expr:` or a direct `ffmpeg:` source). The card then says that the picture
  is not cut.
- **A camera whose password is written in plain text in the Frigate config** (see
  below). By default its picture is not cut and the card says why.

**What Camera Off alone does — and does not do.** Frigate's Camera Off (`frigate/<camera>/enabled/set OFF`) stops Frigate's ffmpeg, so recording, detection, snapshots and the Live dashboard stop, and it survives a Frigate restart (`.runtime_state.json`). It does **not** touch go2rtc: per [Frigate's docs](https://docs.frigate.video/configuration/live/#camera-state) "go2rtc remains active", and go2rtc opens the camera on demand for any new viewer. Without the restream cut, the camera can still be watched through go2rtc: Home Assistant's camera entity, the Frigate card, WebRTC, and RTSP on port 8554 where it is exposed.

**How the cut is made, and camera passwords.** go2rtc cannot bring a deleted stream back without its source. Both go2rtc's API and Frigate's `PUT /api/go2rtc/streams/<name>` accept the source only in the `src` query parameter. Frigate's nginx logs every API request line, query string included, in the add-on log. Frigate Privacy therefore reads the source once from Frigate (`/api/config/raw_paths`, admin only; only the path is logged) and chooses the route:

1. **go2rtc's own API on port 1984** of the Frigate host. The Home Assistant add-on does not publish this port, but it is reachable on the internal add-on network where Home Assistant talks to Frigate. It is not behind nginx, and go2rtc logs API requests only at trace level, so a password written in plain text is not logged. Frigate Privacy checks that it answers before each operation and never sends it a Frigate credential. This is the route used with the add-on.
2. **Frigate's API**, used when the source contains `{FRIGATE_*}` variables (Frigate substitutes them itself; only the variable name is logged) or has no password. `{FRIGATE_*}` variables work in **Docker** installs, where you set the environment yourself; the Home Assistant add-on has no field for them, so add-on users write the password in the URL as the Frigate docs show.
3. **Neither is possible** (go2rtc unreachable and a password written in plain text): the restream is **not** removed. The rest of the pause still applies. The card explains why and what still works. An administrator can allow the cut anyway (card **Buttons and automations** tab or integration options). The password is then written to the Frigate add-on log at every resume, and that log is often attached to bug reports.

If go2rtc becomes unreachable while such a stream is cut, Frigate Privacy does not fall back to Frigate's logged API. Resuming still ends privacy as usual: the camera and its Frigate switches are turned on again, and the stream stays cut, recorded as "restore failed (go2rtc unreachable)". The card says what happened and that viewing from outside comes back after a Frigate restart or once go2rtc answers. Frigate Privacy retries every 30 seconds through go2rtc only, never removes that stream again, and marks it restored when go2rtc answers or a Frigate restart has recreated it. If Frigate reads the camera through its own restream (`preset-rtsp-restream`), recording resumes only once the stream is back. In all routes go2rtc keeps the restored source in Frigate's `/config/go2rtc_homekit.yml` until go2rtc restarts, as for any stream added at runtime. Frigate Privacy itself never stores, logs or shows a source.

Full or Camera Off privacy that was turned on in a version without this cut (for example
6.9.1) and is still on after the update removes the stream once, as soon as Frigate's configuration is loaded.

If a resume cannot restore the stream for another reason, the camera stays private and
the card says so. While Frigate's configuration is not loaded, nobody can tell whether the
stream still works: privacy is then shown as not complete, and Frigate Privacy finishes it
once the configuration is there. When it is loaded but does not contain the camera or the MQTT
prefix, there is nothing to wait for. If privacy ends outside a resume (for example a manual override), the
stream is restored by the 30-second check. If you remove the camera's stream by hand
within two minutes after privacy ended, it is put back after the next privacy.

**Po polsku:** przy zakresie **Przetwarzanie we Frigate** lub **Kamera wyłączona we
Frigate** Frigate Privacy usuwa restream go2rtc kamery przez API Frigate (0.17 lub
nowszy) i przywraca go przy wznowieniu. Nowi widzowie RTSP/WebRTC się nie połączą;
klienci połączeni wcześniej odbierają obraz do rozłączenia. Gdy prywatność jest włączona,
po restarcie Frigate lub go2rtc restream wraca na najwyżej około 30 sekund, po czym jest
ponownie usuwany. Prywatność włączona w wersji bez usuwania restreamu (np. 6.9.1) usuwa go raz
po aktualizacji. Samo wyłączenie
kamery we Frigate nie zatrzymuje go2rtc: nowy widz nadal otworzy restream. Przywrócenie
wymaga wysłania źródła w adresie żądania. Przy dodatku HA robimy to bezpośrednio w API
go2rtc (port 1984 w sieci dodatków), bez logu. Jeśli go2rtc jest nieosiągalne, a hasło jest
wpisane wprost, restream nie jest usuwany i karta to wyjaśnia. Administrator może świadomie
na to zezwolić; hasło trafi wtedy do logu dodatku Frigate. Zmienne `{FRIGATE_*}` działają
tylko w instalacji Docker. Jeśli go2rtc przestanie odpowiadać w trakcie pauzy, a hasło jest wpisane wprost, wznowienie
i tak kończy prywatność (kamera i przełączniki Frigate wracają), a restream zostaje
odcięty ze stanem „nie przywrócono (go2rtc nieosiągalne)”. Integracja nie odcina go już
ponownie, co 30 s próbuje przywrócić go wyłącznie przez go2rtc i zamyka wpis, gdy go2rtc
odpowie albo restart Frigate sam odtworzy strumień.

### Extra Frigate channels

In the Frigate processing scope (or when listed in `features`), the pause also
turns off these per-camera Frigate functions when they can be controlled and read
back:

| Channel | How it is controlled | Needs |
|---|---|---|
| Object descriptions (GenAI) | Frigate's `switch.<camera>_object_descriptions` when enabled, otherwise MQTT | Frigate 0.17+ |
| Review descriptions (GenAI) | Frigate's `switch.<camera>_review_descriptions` when enabled, otherwise MQTT | Frigate 0.17+ |
| Birdseye | MQTT `<prefix>/<camera>/birdseye/set` | Birdseye enabled in Frigate |
| Frigate notifications | MQTT `<prefix>/<camera>/notifications/set` | Frigate 0.14+ |
| Live audio transcription | MQTT `<prefix>/<camera>/audio_transcription/set` | Frigate 0.17+ |

- Capability is detected per Frigate instance and camera from the Frigate
  integration's configuration data (version, MQTT topic prefix, camera config).
  Each channel is shown as supported, **not supported** or **unknown**. Without
  the Home Assistant MQTT integration, MQTT channels
  are not supported. There is no HTTP fallback. While MQTT is not connected, or when it is
  connected to another broker than Frigate, privacy stays not complete: check that both use the
  same broker and that Home Assistant receives `<prefix>/available`. Frigate's configuration and MQTT may
  also appear after Home Assistant has started. The first pause then waits up to
  5 seconds for the current states. Until the state of such a function is known, privacy is
  shown as not complete; it is turned off as soon as the state comes. Frigate does not report
  notifications and live transcription until someone changes them; until then its configuration
  says whether they are on.
- A channel counts as stopped only after a fresh state message or switch state
  confirms it. A timeout is reported as `readback_failed` and the pause as
  partial. Not supported or unknown channels are never reported as stopped, and
  an unknown channel keeps `privacy_enforced` off.
- Channels are switched off before the camera entity; on resume the camera is
  turned on first, then the channels. Resume restores only values this integration
  changed, and only while they still have the value it set. A channel whose state cannot be
  read is told to go on as well; if that is not confirmed, a notification names it. A channel that was told
  to go off but was not confirmed is told to go on again also when it still reads as
  on, because Frigate may carry out the first command late. A channel this
  integration turned off and that someone turns back on during the pause ends the
  pause as overridden, like a switch, and is left as it is.
- Frigate restart (detected through Frigate's MQTT `available` topic, so only with
  MQTT): while Frigate is offline an active pause is reported as partial.
  When Frigate is back online the pause is re-applied (notifications and live
  audio transcription are always re-sent, because Frigate does not keep them
  across its restart) and read back. A Frigate profile change works the same way,
  with reason `profile_changed`. Only a complete readback returns the pause to
  paused. An incomplete re-apply is retried a few times about 15 seconds apart.
  While the Home Assistant camera entity is unavailable after a Frigate restart,
  a camera state published by Frigate after it came back online counts as the
  readback; resume uses the same evidence to confirm the camera is on again.

### Channel indicators and preview

The card shows the HA camera entity, recording, snapshots, object detection,
motion, review alerts, review detections, sound detection and the extra Frigate
channels separately, with state colors and explicit on/off, unknown, unavailable
and not supported labels. During a pause each camera lists the functions confirmed
as stopped, the ones not confirmed, and **HA live view blocked** when this card
blocks its preview. Green means a channel
is on; it does not mean privacy is enforced. Listening via go2rtc and audio in
recordings are shown separately as unknown when there is no evidence for them.
Sound detection does not confirm microphone capture, listening, or whether
recordings contain audio.

Each camera with an active timed operation shows its own backend deadline and
remaining time and a progress indicator. The short deadline follows your profile
and system time zone; full dates, zone and UTC remain in the evidence. The timer keeps counting independently of the selected duration
input; reaching zero means the card is waiting for the backend's verified resume.
Pending, partial, failed and unconfirmed results stay separate. Expand the camera's
per-target evidence to see pause outcomes, resume outcomes and verified states.

**Preview** expands Home Assistant's native camera player in that camera's tile, under the button.
Press **Close preview** to collapse it. Only one preview is open at a time; changing
tabs, leaving the card or losing administrator authority closes it. A Frigate processing or
Camera operation pause closes and blocks this card’s preview until the backend
reports the operation is off, including while pausing, partially applied or resuming.
Other scopes leave the preview available. Camera media is requested only after a click. A visible image alone does not confirm that privacy
is active, and the preview does not change camera controls.

### Period history

Open **Period history**, choose **7 or 30 days**, then press **Read history**.
The timeline shows readable dates and times using your HA profile, defaulting to
your system time zone. Repeated daylight-saving hours include their UTC offset.
Raw UTC timestamps remain in the period details. Switch to **Data** for a table, or select a camera's period to inspect
its channel evidence: what the pause changed, what resume restored, and the last
observed state. Larger histories have pages of 50 periods.

A successful restoration requires evidence for every managed target, including
channels that were already off before the pause. Those channels stay off, unless
someone turned one on during the pause: resume then leaves it on. Pending,
partial, and unconfirmed results remain distinct. A planned deadline is not shown
as an actual end, and a manual override does not count as a verified restoration.

History contains transitions recorded by this integration, not continuous camera
monitoring or a percentage of time protected. Storage is bounded to 200 periods,
30 days and 1 MiB. Existing installations may initially show only the latest
legacy record per camera, with missing dates marked unknown. New transitions
build history automatically; reading it does not issue camera controls.

### Confirmed action results

Pause, resume and schedule changes keep a visible result in the card. **Success**
requires a valid operation response and a fresh state read. A missing response or
failed readback is **Unconfirmed**; confirmed partial work remains **Partial**.
Changing the signed-in account or HA instance discards the previous account's
cached state and late responses.

### Notifications, buttons, automations and scenes

Open Settings → Devices & services → Frigate Privacy → Configure to select a
notification destination and events: errors/partial privacy, manual selected-scope
pause and verified restoration, plus scheduled pause start/restoration. Extra notifications default to off. Messages contain
no camera names, addresses, images or schedule details, and are in English or Polish like Home Assistant. When
only some functions are paused, the message says that the camera may still record. When not everything is known to be
on again after the end, it asks you to check the camera in the card. Notification delivery failures
do not change camera control. Alerts inside Home Assistant always work: privacy ended because
someone turned the camera on, privacy could not be turned off, or something stayed off. They name the camera.

After saving, return to **Buttons and automations** and choose **Refresh saved
settings**. The card shows the saved destination and events, or explains that
notifications are off or unavailable. Choose **Send test** explicitly. The test uses
only your saved destination and a generic message. **Home Assistant accepted** means
HA accepted the request; check the destination to verify delivery. An error or
unconfirmed result never triggers an automatic resend. Notifications work without
trusting an automation. If your phone is missing, configure its HA notification
channel first.

Privacy schedules continue to use the Home Assistant server time zone, shown
above their controls. Changing the display time zone does not move a schedule.
A schedule needs at least one day and different start and end times; an end
earlier than the start runs past midnight. Older saved schedules keep working.

In the card's **Buttons and automations** tab, select cameras, scope and duration,
then copy an example for a dashboard button, script or automation action. For a
physical button, choose its device/event trigger in HA's automation editor and use
that action. To connect a scene, create the indicated boolean helper and the scene
bridge automation, then set the helper on/off in your HA scenes.

Administrator dashboard actions work directly. For a system-triggered automation
or script, explicitly select its entity under **Trusted automations and scripts**
in the integration options. Review its triggers and actions first: this delegates
privacy control to that action. Only its real running HA context is accepted;
a matching state name or parent context is insufficient. Revoking trust applies to
the next action. Direct calls by household members
are denied unless the option below is on. The card provides examples
and opens HA editors; it does not silently create helpers or automations.

### For household members (non-admin)

**Option in the card (6.11).** An administrator can turn on **Household members can
turn camera privacy on and off** in the card's **Buttons and automations** tab (or in the integration
options). A household member then sees, in the same card, a camera list with
**Turn privacy on** and **Turn privacy off**. The option is off by default; turning
it off takes the controls away.

- **Always complete.** A household member always gets full privacy: the camera stops
  recording and detecting and its live view is turned off, whatever default scope an
  administrator selected. This also applies to the `pause_camera` action, the privacy
  switches and the timer buttons. A request for only some functions (`stream_type`
  other than `all`, or `features`) is refused.
- **When the live view may still work**, the card says so next to that camera: it does
  not record, but its stream could not be cut (for example on Frigate older than 0.17,
  or when the camera password is written in the Frigate configuration).
- **When an administrator paused only some functions**, the card says that the camera
  may still record. One press on **Turn full privacy on** pauses the rest; what is
  already paused stays paused meanwhile. If both have an end time, the later one
  counts; otherwise there is none. Turning privacy off then ends the
  administrator's pause as well.
- **Trying again never moves the end.** Once full privacy was requested, a repeated
  request, also from a trusted automation that runs regularly, only finishes what is
  missing. To make it longer, an administrator can use `extend_privacy`. Only after an
  end that failed does the new request decide when privacy ends.
- **"Privacy on" means confirmed.** The card says it only when everything was
  confirmed as stopped. Otherwise it says that privacy is not complete and offers
  another try; Frigate Privacy also keeps trying by itself, including the camera's stream,
  also after a Home Assistant restart. The action, the switches and the buttons show an
  error then.
- **Something did not go off and is unavailable when privacy ends.** Everything else is
  turned on again, and a notification names what to check. A part that was confirmed off
  and is unavailable still keeps the camera private until an administrator tries again.
- **Privacy ended before Frigate had carried out everything.** Frigate can need several
  seconds for a command. Everything the pause told to go off is then told to go on
  again, also when it still reads as on, so a late "off" does not stay. About a minute
  later Frigate Privacy looks once more. It switches nothing then; a notification names
  what is still off, unless a person or an automation turned it off in Home Assistant.
- **Frigate answers late when privacy ends.** Frigate Privacy waits up to 30 seconds for
  each step (the stream, the camera, then all switches together). Until then the card shows
  that privacy is ending; other cameras can be changed meanwhile. Someone who turns privacy
  on again does not have to wait: the button for it works all the time, in the same card too,
  and everything is told to go off at once. The other buttons of that camera wait. In the
  first moment (0.7 seconds) after pressing "turn off" a second tap does not turn privacy on
  again, also when it has already ended by then. "All" then leaves out only that camera.
  Only a request for at least as much privacy stops the end. An administrator who asks for
  a part meanwhile (for example only detection) gets it after the end. If the end fails, all
  of it stays private and the card says so.
- **Privacy could not be turned off.** The camera then stays private: Frigate Privacy keeps
  checking it and turns off again whatever comes on late. The card, the problem entity and a
  notification say that ending privacy failed. It does not try to end it again by itself,
  also when a time or a schedule was over: a person has to. Turning privacy on again also
  settles it. The notification disappears when privacy ends or is turned on again.
- **Privacy could not be turned off before the update to 6.11.** Earlier versions left such a
  camera alone, so someone may have turned it on by hand since then. The update itself turns
  nothing off there. It waits about two minutes after the start, until everything can be read:
  - everything is on: privacy is over, as after any manual change;
  - only a part is on: it stays on and is not looked after any more. One notification names what
    is still off; turning privacy off once more in the card turns it on;
  - everything is off: the camera stays private and is looked after, as described above. One
    notification says that privacy could not be turned off, because someone wanted that earlier.

  Turning privacy on again takes the whole camera to full privacy as usual.
- **Nobody ended privacy, but a restart cut it short before the update to 6.11.** When Frigate was
  missing for a few minutes after a start of Home Assistant, earlier versions stopped looking after
  the camera, and Frigate could come back with everything on. The last request was for privacy, so
  after the update the whole camera is private and looked after again. If something was running, one
  notification says so once all of it is off, and how to turn privacy off. If its time was over in
  the meantime, nothing is turned off: privacy ends as usual.
- **Frigate refuses to turn something on**, for example a function that is not enabled in its
  configuration. When someone tried that shortly before privacy, the part is told to go on again
  at the end, but privacy ends without waiting for it. A notification names it about a minute later.
- **Home Assistant restarts while privacy is ending.** Frigate Privacy finishes the end after
  the start, as soon as Frigate's entities are there. This holds for an end by a person, by its
  time and by a schedule, and for turning the rest on again after someone turned a part on. If
  someone asked for privacy again just before the restart, that request is carried out after the
  start, for the time that is left of it; the same when the integration is loaded again. If
  someone ends privacy, turns a part on or asks for privacy again before that, the newer word counts. An
  end asked for right after the start waits for Frigate's entities, up to 30 seconds. If
  Home Assistant restarts again while it waits, that request is lost and privacy stays on:
  turn it off once more.
- **The integration is removed while privacy is ending.** Everything that is still off is told to
  go on first, including Birdseye and Frigate notifications. What cannot be reached then,
  because Frigate or MQTT does not work, stays off: turn it on yourself.
- **Privacy turned on again right after it ended.** Late commands from the pause before
  can still turn something on. For two minutes that does not end the new pause: what
  stays on for about 10 seconds is turned off again. The same applies when someone turned a
  part on and then turned it off again, or asked for privacy after that. Someone who turns it
  on in Home Assistant after the last request for privacy still ends privacy at once, also
  through an area, a device, a label, a floor or a group. A change made in Frigate or over MQTT cannot be
  told apart from a late command in these two minutes. When privacy ends, everything
  returns to its state before the first pause.
- **Not allowed:** ending privacy that a schedule holds, and changing schedules,
  scopes or any other setting.

While the option is on, the privacy switches read **on** only for complete, confirmed
privacy. With only some functions paused they read **unknown**, for administrators
too. With the option off they work as before. `sensor.<camera>_privacy_state` has the
attribute `full_privacy`, which is `true` only for complete, confirmed privacy.
The other sensors describe the chosen scope, so "Paused" there can mean
only some functions. The logbook shows who turned privacy on.

**Helper path.** Without the option, the card, the camera privacy switches and the
timer buttons are administrator-only.
In the card, a household member then sees only a short note that an administrator
looks after camera privacy. An administrator who prefers a helper to the option can
set it up as follows:

1. An administrator creates a Toggle helper `input_boolean.frigate_privacy`.
2. An administrator adds the automation below and selects it under
   **Trusted automations and scripts** in the integration options.
3. The household member adds the card YAML to their dashboard.

```yaml
alias: Frigate Privacy household toggle
triggers:
  - trigger: state
    entity_id: input_boolean.frigate_privacy
    to: ["on", "off"]
actions:
  - choose:
      - conditions: "{{ trigger.to_state.state == 'on' }}"
        sequence:
          - action: ha_frigate_privacy.pause_camera
            data:
              stream_type: all
    default:
      - action: ha_frigate_privacy.resume_camera
mode: single
```

```yaml
type: entities
title: Frigate Privacy
entities:
  - entity: input_boolean.frigate_privacy
    name: "Camera privacy (all)"
  - type: attribute
    entity: sensor.front_door_privacy_state
    attribute: full_privacy
    name: "Front door: privacy complete"
```

The toggle shows what was asked for; the second row shows whether it is complete.
The toggle pauses all cameras (Frigate processing, no deadline) and resumes them.
Anyone who can change the helper can change camera privacy, so review who can see
that dashboard. A camera with only some functions paused is taken to full privacy too.
Without the option, direct calls by a household member remain denied.

**Dla domowników:** administrator może w zakładce **Przyciski i automatyzacje** włączyć opcję
„Domownik może włączać i wyłączać prywatność kamer”. Domownik widzi wtedy listę kamer
z przyciskami prywatności. Zawsze włącza pełną prywatność: kamera przestaje nagrywać
i wykrywać ruch, a jej podgląd się wyłącza. Jeśli podgląd może nadal działać (np. Frigate
starszy niż 0.17 albo hasło kamery wpisane w konfiguracji Frigate), karta mówi o tym przy
tej kamerze. Jeśli administrator wstrzymał tylko część
funkcji, karta mówi, że kamera może nadal nagrywać, a jedno naciśnięcie „Włącz pełną
prywatność” wstrzymuje resztę; to, co już wstrzymane, takie zostaje. Gdy obie pauzy
mają termin, liczy się późniejszy, a w innym razie terminu nie ma. „Prywatność
włączona” pojawia się dopiero po potwierdzeniu wszystkiego. Gdy czegoś brakuje, Frigate
Privacy samo próbuje dalej (także odciąć strumień kamery i po restarcie Home Assistant),
a domownik może nacisnąć „Spróbuj ponownie”. Jeśli coś się nie wyłączyło, a przy końcu
prywatności jest niedostępne, reszta włącza się z powrotem, a powiadomienie mówi, co
sprawdzić. Część potwierdzona jako wyłączona, która jest niedostępna, nadal zatrzymuje
prywatność, aż administrator spróbuje ponownie. Ponowna próba,
także z automatyzacji uruchamianej regularnie, nie przesuwa końca prywatności;
do przedłużenia administrator ma akcję `extend_privacy`.
Domownik nie może zakończyć prywatności z harmonogramu ani zmienić ustawień,
a dziennik pokazuje, kto włączył prywatność. Gdy opcja jest włączona, przełączniki
prywatności pokazują „włączone” tylko przy pełnej, potwierdzonej prywatności;
przy częściowej ich stan jest nieznany, także dla administratora.
Bez tej opcji domownik widzi w karcie tylko krótkie zdanie, że prywatnością kamer
zajmuje się administrator. Zamiast opcji administrator może utworzyć pomocnik
`input_boolean.frigate_privacy` i powyższą automatyzację, a następnie wybrać ją
w opcjach integracji jako zaufaną. Kartę z przełącznikiem z drugiego bloku YAML
dodaje się wtedy do pulpitu domownika. Przełącznik włącza
i wyłącza prywatność wszystkich kamer.

### Security and privacy boundaries

- The card never reads a Home Assistant token, calls configuration REST endpoints,
  creates helpers/automations, or calls camera/switch/services directly.
- The card has no compatibility control mode. If the integration is unavailable,
  every mutating control is removed and setup guidance is shown.
- The backend accepts only currently discovered cameras for a new pause. Requests do
  not construct arbitrary entity targets, and persisted resume targets are checked
  against the Frigate Entity Registry allowlist before any side effect.
- Startup recovery waits briefly for late Frigate entities without rewriting the
  saved exact-target plan. Permanently missing targets become an explicit per-camera
  error with evidence; they do not block healthy cameras indefinitely.
- Pause, resume, and schedule mutations support bounded idempotency keys. Delayed
  retries from an older camera generation cannot undo a newer privacy decision.
  Corrupt or saturated replay protection blocks new mutations before side effects;
  the admin card reports a stable, non-sensitive reason instead of silently resetting
  protection.
- Schedules and transition evidence are stored locally in Home Assistant Store. The
  Store uses private atomic writes, and a write is not treated as successful when
  Home Assistant reports a serialization or filesystem failure. The
  browser keeps only harmless presentation preferences such as selected duration,
  stream scope, and dismissal of the introduction.
- Detailed household timing, entity topology, operation IDs and per-target evidence
  are returned only to administrators. With the household option on, household members get
  a reduced camera list and its privacy state, without that detail. The automation-facing binary
  sensor exposes a deliberately reduced state summary.
- No telemetry is sent. Support links are ordinary external links and open only when
  selected by the user.

### Stop Frigate completely (hard stop)

A per-camera pause cannot end go2rtc sessions that are already connected, and on
Frigate older than 0.17 it cannot remove the restream (RTSP/WebRTC) at all, because
go2rtc runs inside Frigate. The hard stop is an opt-in way to stop them:
Frigate Privacy stops the **whole Frigate add-on** through the Home Assistant
Supervisor and starts it again later.

**What it does**

- Calls `hassio.addon_stop` for the Frigate add-on, then reads the add-on state
  back from the Supervisor. It is reported as stopped only after the Supervisor
  says `stopped`; otherwise it is shown as a problem.
- While Frigate is stopped there is, for **all cameras**: no recording, snapshots,
  detection or Frigate notifications, no live view in Home Assistant, no Frigate
  UI, and no go2rtc restream or audio, also for clients that were connected.
- With a duration, Frigate is started again automatically (`hassio.addon_start`,
  confirmed the same way). Without a duration it stays stopped until you start it.
- The state and deadline are saved before the add-on is touched. After a Home
  Assistant restart an expired deadline starts Frigate; a future one is kept.
- A start that is not confirmed is retried a few times, turns on
  `binary_sensor.frigate_privacy_frigate_hard_stop_problem`, fires
  `ha_frigate_privacy_frigate_hard_stop_failed` and creates a Home Assistant
  notification. Frigate is never left stopped silently.
- While the hard stop is active, per-camera pause, resume and extend are refused
  with a clear message ("Frigate was stopped by Frigate Privacy"); schedules and
  deadlines wait. Existing per-camera pauses are kept. When Frigate is back
  online they are re-applied and read back by the same path that handles a
  Frigate restart (this needs the MQTT integration, like that path). About two
  minutes after the start, schedules and deadlines run again.
- If someone starts the add-on outside Frigate Privacy (for example in
  Settings → Add-ons), the next check notices it and ends the hard stop.

**Requirements**

- Home Assistant OS or a Supervised install, with a Frigate add-on installed
  (for example `ccab4aaf_frigate`, `ccab4aaf_frigate-fa`, `ccab4aaf_frigate-beta`
  or `ccab4aaf_frigate-fa-beta`). The Frigate Proxy add-on is not offered: it does
  not run Frigate.
- Turn on **Allow stopping the Frigate add-on** under Settings → Devices &
  services → Frigate Privacy → Configure (off by default). If several Frigate
  add-ons are installed, choose the one to stop there.

**Limitation:** on Docker or Core installs, or when Frigate runs on another
machine, Frigate Privacy cannot stop Frigate: the control is hidden and the
actions refuse with an explanation. The hard stop never affects the camera's own
stream or app, which may still send video and audio.

In the card, **Stop Frigate completely** sits right below **Privacy for all**
(15 min, 30 min, 1 h or until started) and asks for confirmation with the list
of consequences. While it is active the card shows "Frigate stopped by Frigate
Privacy", the remaining time and a **Start Frigate** button. Camera privacy
buttons and the live preview stay unavailable until Frigate is running again.

![Stop Frigate completely, available after it is turned on in the options](docs/screenshots/card-hard-stop-light.jpg)

[Phone, dark, Polish: Frigate stopped, camera controls waiting](docs/screenshots/card-hard-stop-mobile-dark.jpg)

**Example — stop Frigate completely while guests are over, start it when they leave:**

```yaml
alias: Frigate off for guests
triggers:
  - trigger: state
    entity_id: input_boolean.guests
actions:
  - choose:
      - conditions: "{{ trigger.to_state.state == 'on' }}"
        sequence:
          - action: ha_frigate_privacy.stop_frigate
            data:
              duration_minutes: 240
    default:
      - action: ha_frigate_privacy.start_frigate
mode: single
```

Select this automation under **Trusted automations and scripts** first. The
duration is a safety net: Frigate starts again after 4 hours even if the helper
is never turned off.

## Screenshots

| Light | Dark |
|---|---|
| ![Control tab, light theme](docs/screenshots/card-cameras-light.jpg) | ![Control tab, dark theme](docs/screenshots/card-cameras-dark.jpg) |

*Synthetic, privacy-safe fixtures show the current Control tab. Dark mode follows
your Home Assistant theme automatically. These screenshots contain no camera images
or household data.*

![Recorded privacy periods and restoration status](docs/screenshots/card-history-light.jpg)

The stream detail shows about how many streams the camera has in the Frigate settings and who may still see the picture. It does not count viewers.

![Synthetic stream coverage detail](docs/screenshots/card-stream-coverage-light.jpg)

![Notification setup with saved settings](docs/screenshots/card-notifications-light.jpg)

[Polski: ustawienia powiadomień](docs/screenshots/card-notifications-pl.jpg)

Mobile first screens: [light](docs/screenshots/card-mobile-light.jpg),
[dark, Polish](docs/screenshots/card-mobile-dark.jpg).

![Compact single-camera card, dark theme](docs/screenshots/card-compact-dark.jpg)

*The history example uses synthetic transition evidence, including one verified
restoration and one incomplete pause. Live HA installation and control tests are
recorded separately from these documentation fixtures.*

## Installation

First install and configure the Frigate integration so its cameras and switches
are available in Home Assistant. Frigate Privacy controls those existing entities.

For Home Assistant 2026.10 and earlier, install with HACS:

1. Open HACS → Custom repositories.
2. Add `https://github.com/MacSiem/ha-frigate-privacy` as category **Integration**.
3. Install **Frigate Privacy** and restart Home Assistant.

Starting with Home Assistant 2026.11, use the [built-in Marketplace](https://www.home-assistant.io/integrations/marketplace/)
under Settings → Marketplace. Search for **Frigate Privacy** if it is listed; otherwise,
choose **Add from link** and enter
`https://github.com/MacSiem/ha-frigate-privacy`, then install the repository.
The Marketplace uses the same repository `hacs.json` metadata ([publisher details](https://contributors.home-assistant.io/marketplace/how-it-works/)).
When upgrading Home Assistant, existing HACS installations migrate to the
Marketplace. Existing My Home Assistant links for HACS repositories still open
the repository there.

After installation, go to Settings → Devices & services → Add integration →
**Frigate Privacy**. Administrators can open **Frigate Privacy** from the sidebar,
or add the card below.

The integration keeps exactly one Lovelace resource for the card in storage mode.
If an old Dashboard download of this repository is installed too, the newer copy
serves the card (the integration's copy when both have the same version), and this
follows every update or removal of the old download without a restart. A copy you
added yourself at another path is left unchanged, and nothing is added next to it.
With YAML-managed resources your configuration is never edited; the integration adds
its card as a frontend module when needed. No manual resource is needed.

### Moving from the old Dashboard card (4.x)

Version 4.x was only a card, installed as category Dashboard (Lovelace). Your
dashboards need no editing: the card type is still `custom:ha-frigate-privacy`.

End any running privacy pause in the old card before you start.

1. In the Marketplace (or HACS), uninstall the old **Frigate Privacy** entry, then also
   remove the repository from the list. As long as the old entry is there, the
   Marketplace does not add the integration from the same repository: it answers that
   the repository "is already in the Marketplace" (`repository_exists`).
2. Install Frigate Privacy as an **Integration** as described above and restart
   Home Assistant.
3. Go to Settings → Devices & services → Add integration → **Frigate Privacy**, then
   reload dashboards that are already open.

- Between steps 1 and 3 the card on your dashboards shows an error for a while. It
  comes back once the integration is added.
- If you already chose **Update** on the old entry, you have the new card without the
  integration. It says "Frigate Privacy integration is unavailable" and lists these
  same steps to an administrator; start with step 1. A household member is asked to
  contact an administrator.
- If the old card is still installed when the integration is added (for example when
  you copied the integration's files yourself), the integration takes over by itself.
  Removing or updating the old entry later does not break the card. If you disable or
  remove the integration first, the old card gets its place back.
- Schedules of the 4.x card are not carried over. Before you add your schedules again in
  the **Schedule** tab, delete the automations that the 4.x card created in Settings →
  Automations & scenes ("Frigate Privacy - Resume cameras when timer expires" and every
  "Frigate Privacy Schedule: …"), because they keep running without the old card and can
  turn your cameras back on while privacy is active.
- If you added the optional 4.x sidebar panel to `configuration.yaml`, remove that
  `panel_custom` entry. It points to the old file and keeps the integration's own panel
  from being added.
- Household members cannot turn privacy on until an administrator allows it: turn on
  **Household members can pause and resume privacy** in the integration options, or
  **Household members can turn camera privacy on and off** in the card's **Actions**
  tab. It is the same option, off by default; see
  [For household members](#for-household-members-non-admin).

The one-line support link is visible only to administrators. Set
`show_support: false` in the card configuration to hide it; dismissing it is
remembered in this browser.

## Quick start

```yaml
type: custom:ha-frigate-privacy
```

That's it. For an administrator, the card lists discovered Frigate cameras with
pause/resume controls, backend-confirmed state, and the schedule editor. Each
camera shows the current HA camera entity, recording switch, and sound-detection
switch status. **Preview** expands Home Assistant's native camera card inside
the selected camera tile. Close it with the same button; the tool fetches no
frames before an administrator opens it. An unavailable
sound-detection switch is shown as unavailable rather than assumed to be on.

## Card options

Use the visual editor to set the card size, title, default tab, visible tabs,
camera filter, quick actions, appearance, help and project-support link. The default tab must stay visible.
Unrecognized configuration keys survive edits. Camera IDs or `camera.*` entity
IDs restrict the control list, bulk actions, state evidence, header summary and
period history; an empty list means all discovered cameras. Schedules still apply
to all discovered cameras, including cameras hidden by the filter; the schedule
form makes that scope explicit. These presentation options do not change
administrator permissions or stored camera state.

```yaml
type: custom:ha-frigate-privacy
cameras:
  - front_door
compact: true
default_tab: control
tabs: [control, state, actions]
show_help: false
show_support: false
```

Compact view shows one camera at a time, its timer actions and an explicit route
to full controls and notification settings. With several configured cameras,
choose the camera from its selector. Help starts collapsed below 500 px; closing
it is remembered for the signed-in user and HA instance in this browser.
Full and compact cards support Sections (including 3 columns), Masonry and Panel.
On a phone or in a narrow column the tabs wrap into two even rows. In the
sidebar panel on a phone, or with the sidebar hidden, Home Assistant's toolbar
with the menu button and the title is shown at the top.

### Card sizes and appearance

`variant` picks the card size. Without it the card looks exactly as before,
and `compact: true` keeps its one-camera compact view.

| `variant` | What it shows | Sections grid |
|---|---|---|
| `button` | One row: shield icon, name, paused count and the nearest end time if it fits; quick actions when wide enough | 6 columns × 1 row |
| `tile` | The same summary with one quick action | 6 columns × 1–2 rows |
| `compact` | Summary, the nearest end time or next schedule, and up to three quick actions | 12 columns, 2 rows or more |
| `full` | All tabs and controls (the default) | 12 columns × 4 rows |

The summary reads, for example, "2 of 3 paused · Until 22:15", "All recording ·
Schedule 22:00" or "1 problem". Button and tile use a Bubble
Card style icon circle; the icon turns amber while a change is being applied
and red when a pause failed, a Frigate stop has a problem or the integration is
not available (`accent: theme` uses the theme colour instead). On the compact
size the icon is also green while cameras are paused.
`cameras` limits the summary and the quick actions to those cameras.

Quick actions are for administrators only: `pause_all_15` (pause every visible
camera for 15 min), `pause_all_30`, `resume_all` (asks for confirmation, like
the full card) and `extend_15` (adds 15 min to every timed pause). The default
is `pause_all_15`, `resume_all` and `extend_15`; a button appears only when it
applies. Household members see the same summary, read-only, from the
integration's entities. Tapping the card opens the full card in a window with
the card's name in its header (the card itself is never enlarged in place); Esc,
the close button or browser back closes it and returns focus to the card;
`tap_target`, `hold_action` and `double_tap_action` can open entity details or
another view instead.

```yaml
type: custom:ha-frigate-privacy
variant: button
```

```yaml
type: custom:ha-frigate-privacy
variant: tile
title: Garden cameras
cameras:
  - camera.garden
  - camera.driveway
```

```yaml
type: custom:ha-frigate-privacy
variant: compact
quick_actions: [pause_all_15, resume_all, extend_15]
```

A pill button like a bubble-card button, full width, with small "15 min",
"30 min" and "Resume" buttons on the right:

```yaml
type: custom:ha-frigate-privacy
variant: button
appearance: pill
name: Prywatność
quick_actions: [pause_all_15, pause_all_30, resume_all]
grid_options:
  columns: 12
```

![Card sizes on a phone: two half-width buttons, a pill button with quick actions, a tile and a compact card, dark theme](docs/screenshots/card-sizes-dark-390.jpg)

[Same sizes at 1280 px, light theme](docs/screenshots/card-sizes-light-1280.jpg)

Other appearance keys: `appearance: card | flat | pill`, `accent: state | theme`,
`icon`, `name`, `show_icon`, `show_name`, `show_state` and, for the full card,
`show_header`. Themes and card-mod can set `--ha-tools-card-background`,
`--ha-tools-card-border`, `--ha-tools-card-radius`, `--ha-tools-accent` and
`--ha-tools-pill-height` on the card. A half-width button on a phone shows only
the icon, name and state; quick actions appear from about 240 px wide, and as
small labelled pills from 300 px. Below 480 px there are at most two of them (15 minutes
and "Resume"), so that the name and the state stay whole; "Until <time>" is left out when
there is no room for it.

### Pause or resume from an automation

Use Home Assistant actions `ha_frigate_privacy.pause_camera` and
`ha_frigate_privacy.resume_camera`. The pause action accepts the `stream_type`
values listed above; omitting it defaults to `all`. Instead of `stream_type` you can
pass `features`, a list of individual functions (the individual scopes above plus
`object_descriptions`, `review_descriptions`, `birdseye`, `notifications`,
`audio_transcription`). Using both is rejected. For example:

```yaml
action: ha_frigate_privacy.pause_camera
data:
  camera: front_door
  stream_type: audio_detection
  duration_minutes: 30
```

```yaml
action: ha_frigate_privacy.pause_camera
data:
  camera: front_door
  features: [birdseye, notifications, recordings]
response_variable: privacy
```

With `response_variable`, the action returns per-camera results:
`results[].targets` (per Frigate entity) and `results[].channels` (per extra
channel) with values such as `paused`, `preexisting_off`, `missing`,
`unsupported`, `unknown` or `readback_failed`. `ha_frigate_privacy.get_status`
returns the current state of each camera (state, enforced, scope, features,
source, deadline, per-target results and channel capability) and changes nothing.

Resume with `ha_frigate_privacy.resume_camera` and the same `camera` identifier.
The backend uses the existing Frigate HA entities and their `switch.turn_off` /
`switch.turn_on` or `camera.turn_off` / `camera.turn_on` actions as appropriate;
it verifies outcomes and restores only targets it changed. Action calls require an
administrator or an explicitly trusted running automation or script.

### Add time from an automation

```yaml
action: ha_frigate_privacy.extend_privacy
data:
  camera: front_door
  duration_minutes: 15
```

This adds to the stored finite deadline, also when privacy is just ending (then it stays on).
`camera`, `camera_entity_id` and `cameras`
accept the same references as pause/resume. An optional `operation_id` makes a
retry idempotent; reuse it only for that exact request. Native entity actions and
services retain the existing administrator or explicitly trusted running
automation/script requirement. Entity IDs shown here are examples: HA assigns
names using the installation's language and existing registry entries. Existing
`privacy_active` IDs remain unchanged.

## Entities for automations

| Entity | Meaning |
|---|---|
| `binary_sensor.<camera>_privacy_active` | `on` while a privacy transition record is active, including `pausing`, `paused`, `resuming`, `partial` and `error` |
| `binary_sensor.<camera>_privacy_enforced` | `on` only while the pause is `paused` and every target the integration controls is confirmed; `off` while any channel is unknown, and during a Frigate restart or profile change until the re-apply is read back |
| `sensor.<camera>_privacy_state` | `active`, `pausing`, `paused`, `partial`, `resuming`, `error` or `overridden` |
| `select.<camera>_privacy_scope` | Default scope for the privacy switch and timer buttons of this camera (default `all`); kept across restarts. Changing it does not touch the camera. |
| `switch.<camera>_privacy` | Turn privacy on/off through the same guarded services, with the default scope; a partial or transitional pause is unknown, rather than a false confirmed ON. Turning on without a duration is indefinite. |
| `button.<camera>_privacy_15_minutes` / `_30_minutes` / `_60_minutes` | Start the corresponding timer for this camera with its default scope. |
| `sensor.<camera>_privacy_until` | Backend deadline as an aware timestamp; unknown for inactive or indefinite privacy. |
| `sensor.frigate_privacy_last_outcome` | Confirmed, partial or error for the latest completed control outcome; unknown before evidence exists. |
| `binary_sensor.frigate_privacy_frigate_hard_stop_active` | `on` while Frigate Privacy keeps the Frigate add-on stopped, or a stop or start is not yet confirmed. Attributes: `phase` (`stopping`, `stopped`, `starting`, `stop_failed`, `start_failed`, `idle`), `addon`, `ends_at`. Only on Supervisor installs with a Frigate add-on. |
| `binary_sensor.frigate_privacy_frigate_hard_stop_problem` | `on` while a stop or start of the Frigate add-on was not confirmed by the Supervisor. |
| `switch.frigate_privacy_all_cameras_privacy` | `on` while every discovered camera is paused, `off` while one or more cameras record, unknown while a pause is being applied, resumed, partial or failed. Attributes `cameras` and `paused` are counts. Turning on pauses the cameras that are not paused yet with their default scope, without a time limit; turning off resumes all. Administrator only. |
| `sensor.frigate_privacy_cameras_paused` | Number of cameras whose pause is confirmed (`paused`). Attribute `cameras` is the number of cameras. |
| `sensor.frigate_privacy_next_privacy_end` | The nearest automatic resume time of any timed pause; unknown when no pause has an end time. |
| `binary_sensor.frigate_privacy_privacy_problem` | `on` while any camera pause is partial or failed, a resume is blocked, or a Frigate stop or start has a problem. Attribute `cameras` is the number of cameras with a problem, `hard_stop` is `true` for a Frigate stop or start problem. |

The `phase` attribute distinguishes a confirmed selected-scope pause from a
pending or failed transition. Even `paused` does not guarantee that an unsupported
camera stopped streaming. Use the card's video status and target evidence too.

### Actions

| Action | Purpose |
|---|---|
| `ha_frigate_privacy.pause_camera` | Pause with `stream_type` or `features`; optional `duration_minutes`, `operation_id`; optional response with per-target results |
| `ha_frigate_privacy.resume_camera` | Resume and restore only values this integration changed |
| `ha_frigate_privacy.extend_privacy` | Add minutes to a finite manual pause |
| `ha_frigate_privacy.get_status` | Read-only status per camera (response only), plus `hard_stop` (phase, add-on, deadline) and `frigate_stopped` per camera |
| `ha_frigate_privacy.stop_frigate` | Stop the whole Frigate add-on (opt-in, Supervisor installs only); optional `duration_minutes` (1–1440), without it Frigate stays stopped until started. Fails unless the Supervisor confirms `stopped`. |
| `ha_frigate_privacy.start_frigate` | Start the Frigate add-on again. Fails unless the Supervisor confirms `started`. |

All actions require an administrator or an explicitly trusted running automation
or script.

### Events and device triggers

| Event | When |
|---|---|
| `ha_frigate_privacy_paused` | A pause (or a re-apply after a Frigate restart or profile change) was confirmed |
| `ha_frigate_privacy_resumed` | A pause ended and its targets were restored. `reason: restream_not_restored` means the camera is on again but its go2rtc restream waits for go2rtc's API (see the restream section) |
| `ha_frigate_privacy_partial` | A pause is incomplete, including while Frigate is offline or after a profile change |
| `ha_frigate_privacy_failed` | A pause or resume failed and privacy is held |
| `ha_frigate_privacy_overridden` | A managed target was re-enabled outside the integration |
| `ha_frigate_privacy_frigate_stopped` | The Supervisor confirmed that the Frigate add-on was stopped by the hard stop. Data: `addon`, `ends_at`, `source` |
| `ha_frigate_privacy_frigate_started` | The Frigate add-on is running again after a hard stop. Data: `addon`, `source` (`manual`, `automation`, `deadline`, `recovery`, `retry` or `external`) |
| `ha_frigate_privacy_frigate_hard_stop_failed` | A stop or start of the Frigate add-on was not confirmed. Data: `action` (`stop` or `start`), `addon`, `reason`, `addon_state` |

Event data: `camera_id`, `scope`, `phase`, `source` (`manual`, `schedule` or
`automation`), `ends_at`, `operation_id`, and `reason` or `features` when present.
Each camera device offers the same five device triggers in the automation editor,
and the events appear in the logbook. The three hard-stop events are not per
camera, so they have no device triggers; use an event trigger. They appear in the
logbook too.

**Example — pause all cameras when everyone is home:**

```yaml
alias: Privacy when everyone is home
triggers:
  - trigger: state
    entity_id: zone.home
    to: "2"
actions:
  - action: ha_frigate_privacy.pause_camera
    data:
      stream_type: all
mode: single
```

Select this automation under **Trusted automations and scripts** first. Use your
own household size in `to:`.

**Example — a physical button toggles one camera:**

```yaml
alias: Privacy button
triggers:
  - trigger: state
    entity_id: event.hallway_button
actions:
  - action: switch.toggle
    target:
      entity_id: switch.front_door_privacy
mode: single
```

The switch uses the scope chosen in `select.front_door_privacy_scope`.

**Example — notify when privacy is incomplete:**

```yaml
alias: Privacy incomplete
triggers:
  - trigger: event
    event_type: ha_frigate_privacy_partial
actions:
  - action: notify.notify
    data:
      message: >-
        Privacy for {{ trigger.event.data.camera_id }} is incomplete
        ({{ trigger.event.data.reason | default('check the card') }}).
mode: queued
```

**Example — indicate a confirmed selected-scope pause:**

```yaml
alias: Privacy indicator
trigger:
  - platform: state
    entity_id: binary_sensor.living_room_privacy_active
    attribute: phase
    to: "paused"
condition:
  - condition: state
    entity_id: binary_sensor.living_room_privacy_active
    state: "on"
action:
  - service: light.turn_on
    target: { entity_id: light.privacy_indicator }
mode: single
```

## FAQ

**Do I have to configure anything?**
Configure Frigate in Home Assistant first. Then install → add Frigate Privacy
integration → open its sidebar or add the card. Cameras are discovered from
Frigate's own switches; no extra Frigate Privacy YAML is needed.

**Which Frigate entities are recognized?**
Camera discovery uses the `_detect` and `_recordings` switches. The control layer
also recognizes current and legacy recording, snapshot, motion, audio, and review
switch suffixes when those entities exist.

**What happens if something fails during resume?**
The camera stays private. Every target that was told to go on during the failed resume is
told to go off again, the pause is kept complete like any other, and a persistent
notification says that privacy could not be turned off. Only a person tries to end it
again. If Home Assistant no longer has exactly the targets that the pause stored, the
record stays in `error` and nothing is guessed. It does not claim the camera is active until
the changed targets pass readback. Task cancellation follows the same privacy-first
path: compensation and evidence persistence finish before cancellation propagates.

**What happens if I manually re-enable a Frigate target during privacy mode?**
The integration marks the pause as a terminal manual override: within seconds for a change made by a Home Assistant user, after about 10 seconds for a change without one (Frigate UI, MQTT), once the target is still on; a target that goes back off by itself (a delayed MQTT echo) does not end the pause, and neither does a late command from a pause that ended less than about two minutes before this one, or a change in the first 10 seconds after the integration's own command that Home Assistant attributes to that command: both are turned off again. An automation that turns privacy on and minutes later, in the same run, turns a target on does end the pause. The target you turned
on stays on; the other targets of the pause return to their state before it (the
ones the pause turned off are turned on again, the ones that were already off stay
off), so a manual override never leaves functions off for good. A Home Assistant
notification, in English or Polish, names the camera, what was turned on and what you can do.
For a schedule, the same active coverage is not
immediately re-applied; a later schedule occurrence can start a fresh pause.

A Home Assistant restart is never such a change. After a start Frigate's entities can
report their defaults (everything on) until Frigate's MQTT state arrives. A pause
counts as overridden only after Home Assistant has read all of its targets back off
in the current run; until then the integration keeps privacy on and turns the targets
off again through Home Assistant's switch and camera services, with growing intervals
(15 seconds up to 5 minutes) until they read back off, also after an attempt that
failed. The card shows "Restoring privacy after the Home Assistant restart" meanwhile.
Only one thing counts at once also then: a person who turns a part on in Home Assistant.
"Its targets" are the whole scope of the pause: the camera and every Frigate switch of
the chosen scope, also those that were already off when the pause started. They stay
off until the pause ends and then return to their state before it. A target whose state
before the pause is unknown (for example one added to a pause stored by an earlier version)
is not turned on when the pause ends: it stays off, and a Home Assistant notification and
the card name it so you can turn it on manually if needed.

**Can guests (non-admin users) view or control the card?**
Not by default: the card shows them one short sentence and asks for no camera or schedule data.
An administrator can turn on **Household members can turn camera privacy on and off**. They then see
a list of cameras and can turn full privacy on and off, but cannot change schedules or settings.
See [For household members](#for-household-members-non-admin).

**Po polsku: co się dzieje, gdy prywatność wyłączę, zanim Frigate wszystko wykona?**
Frigate może potrzebować kilku sekund na polecenie. Wszystko, co prywatność kazała wyłączyć,
dostaje wtedy polecenie włączenia, także gdy nadal jest odczytywane jako włączone. Po około
minucie integracja sprawdza to jeszcze raz: niczego już nie przełącza, ale powiadomienie wymienia
to, co nadal jest wyłączone, chyba że wyłączył to użytkownik Home Assistanta. Gdy prywatność się
skończy, bo ktoś włączył kamerę lub jej funkcję, powiadomienie podaje kamerę i co można zrobić.

**Po polsku: co robi aktualizacja do 6.11 z kamerą, której prywatności wcześniej nie udało się wyłączyć?**
Sama niczego tam nie wyłącza. Jeśli wszystko zostało już włączone ręcznie, prywatność jest
zakończona. Jeśli włączona jest tylko część, ta część działa dalej, a jedno powiadomienie wymienia,
co nadal jest wyłączone; włączysz to, wyłączając prywatność na karcie jeszcze raz. Jeśli wszystko jest wyłączone,
kamera pozostaje prywatna, a jedno powiadomienie mówi, że nie udało się wyłączyć prywatności.

Inaczej jest, gdy prywatności nikt nie wyłączał, a przerwał ją tylko restart Home Assistant, po którym
Frigate długo nie wracał. Ostatnim poleceniem było wtedy włączenie prywatności, więc po aktualizacji cała
kamera znowu jest prywatna. Jeśli coś działało, powie o tym jedno powiadomienie. Jeśli czas prywatności
już minął, nic nie jest wyłączane i prywatność normalnie się kończy.

**Po polsku: dlaczego drugie stuknięcie zaraz po wyłączeniu prywatności nic nie robi?**
Przez pierwsze 0,7 sekundy nie włącza ono prywatności z powrotem, także gdy zdążyła się już skończyć.
„Wszystkie” pomija wtedy tylko tę kamerę.

**Does this send data anywhere?**
No telemetry is implemented. Schedules and state are stored locally by Home
Assistant and included in Home Assistant backups. If the storage file is restored while Home Assistant is running, the integration reloads it before the next operation. If the file is damaged or unexpectedly missing, operations fail instead of overwriting it; restore a valid backup and retry. Avoid changing the file concurrently with an operation. At most 256 schedules can be created. If an older file already contains more, all are retained and can be edited or deleted; new schedules can be added once fewer than 256 remain.

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## Support

- [Buy Me a Coffee](https://buymeacoffee.com/macsiem)
- [PayPal](https://www.paypal.com/donate/?hosted_button_id=Y967H4PLRBN8W)

## License

MIT, see [LICENSE](LICENSE).
