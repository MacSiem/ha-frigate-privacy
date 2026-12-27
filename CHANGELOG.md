# Changelog

## 6.11.1 (2026-12-27)

- Prevent new schedules from exceeding the 256 limit while retaining and allowing recovery of older oversized lists.
- Detect restored or damaged privacy storage while Home Assistant is running. Restored state is reloaded; invalid or missing storage blocks changes until a valid backup is restored.

## 6.11.0 (2026-12-23)

- **go2rtc restream cut.** With Frigate processing (`all`) or Frigate Camera Off (`camera`) on Frigate 0.17 or newer, the camera's go2rtc restream is removed through Frigate's API and restored on resume, so new RTSP/WebRTC viewers cannot connect. The result is read back from go2rtc. If Frigate is unreachable, the pause is reported as partial and the cut is applied as soon as Frigate answers.
- While privacy is on, after a Frigate or go2rtc restart the stream is removed again when Frigate reports online and by a check every 30 seconds. A cut left behind by privacy that ended outside a resume is restored by the same check. If the stream cannot be restored on resume, the camera stays private, with one exception described below: a password written in plain text while go2rtc does not answer.
- What is still NOT blocked: clients already connected before the pause, a stream whose source is the camera itself, the camera's own app, and up to about 30 seconds after a Frigate restart. The picture is also not cut with Frigate older than 0.17, when the Frigate integration has no administrator role in Frigate, or when a stream source cannot be restored safely (several sources, `exec:`, `echo:`, `expr:` or a direct `ffmpeg:` source). The card then says that the picture is not cut.
- Camera passwords never reach a log by default. Restoring a stream needs its source in the request's query string, which Frigate's nginx logs. Frigate Privacy therefore uses go2rtc's own API (port 1984 on the add-on network, not behind nginx) when it answers. A source with a `{FRIGATE_*}` variable (Docker installs) goes through Frigate as the placeholder. When neither route avoids the log, the restream is kept and the card says why. An administrator can explicitly allow the cut anyway (option "Also cut restreams of cameras whose password is written in the Frigate config", off by default). Camera Off alone never stops go2rtc; the card and README say what still works without the cut.
- **Household members.** A new administrator option (card Buttons and automations tab or integration options, off by default) lets non-admin users turn camera privacy on and off from the card or with `pause_camera` / `resume_camera`, the privacy switches and the timer buttons. They always get full privacy, whatever default scope is selected; they cannot end privacy that a schedule holds or change settings. The logbook shows who turned privacy on.
- **"Privacy on" is always complete for household members.** If an administrator paused only some functions, the card says that the camera may still record, and one press takes it to full privacy without turning anything back on. If something could not be confirmed, the card, the action, the switches and the buttons say so. The small card sizes no longer count such a camera as paused.
- While the household option is on, the privacy switches read "on" only for complete, confirmed privacy and "unknown" when only some functions are paused. With the option off nothing changes. The privacy state sensor has a new attribute, `full_privacy`.
- A trusted automation that asks for full privacy now gets it also on a camera where only some functions were paused. Before, that camera was left as it was. An administrator's own request still leaves an existing pause unchanged.
- If a camera is private but its live view may still work, the card says so next to that camera, also when it is not known whether the picture is cut.
- The logbook no longer calls a pause of only some functions a confirmed privacy pause.
- **The old Dashboard card (4.x) is taken over by itself.** When it is still installed next to the integration, dashboards and the sidebar panel now load the integration's card, and removing or updating the old HACS or Marketplace entry no longer leaves dashboards with "Configuration error" until a restart. If only the old card was updated, it now tells an administrator how to add the integration. No dashboard has to be edited. Delete the automations that the 4.x card created ("Frigate Privacy - Resume cameras when timer expires" and every "Frigate Privacy Schedule: …"): they keep running without it and can turn cameras back on while privacy is active. See "Moving from the old Dashboard card (4.x)" in the README.
- **Schedules per camera or group.** A schedule can cover chosen cameras or Frigate camera groups; with nothing chosen it covers all cameras, as before. Overlapping windows are combined per camera.

**More reliable pauses**

- A Home Assistant restart no longer ends privacy by itself. Frigate can report its cameras as on right after the start; Frigate Privacy turns them off again and keeps trying until they read back off. Meanwhile the card says "Restoring privacy after the Home Assistant restart" and does not call anything confirmed.
- "Paused" and "Confirmed stopped" now appear only when every part of the chosen scope reads back off, also parts that were already off before the pause.
- When privacy ends, each part returns to its state before the pause. If that state is unknown, the part stays off, and a notification and the card name what to turn on yourself. This also holds for a part that went off late or only after another try, and when Home Assistant restarted while privacy was being turned on.
- A pause that is not complete keeps trying to turn off what is missing, including the camera's stream, and becomes complete by itself, also after a Home Assistant restart in the middle of turning it on. It does not turn off again what someone turned on meanwhile.
- A part that did not go off and is unavailable when privacy ends no longer keeps the rest of the camera private. A notification names it.
- Privacy turned off before Frigate had carried out every command no longer leaves the camera or recording off. Everything the pause told to go off is told to go on again, also when it still reads as on. About a minute later a notification names anything that is still off, unless a person or an automation turned it off in Home Assistant. What you turn off during that minute is remembered.
- The notification that privacy could not be turned off disappears once privacy ends or is turned on again. So does the one about a part that did not turn on again.
- Privacy can be turned on, off and on again quickly. A late command from the pause before no longer ends the new one: for two minutes, what it turns on is turned off again. Someone who turns the camera or a function on in Home Assistant still ends privacy at once. In the end everything returns to its state before the first pause, also with a pause of only some functions in between.
- Turning privacy off now waits up to 30 seconds for each step when Frigate answers late. Before, it gave up after about 2 seconds and the camera stayed private with an error. If it does fail, everything that was already told to go on is told to go off again.
- When turning privacy off fails, the camera stays private and is looked after like in any other pause: whatever comes on late is turned off again, and "Try again" works. The card, the problem entity and a notification still say that it failed, and only a person tries to end it again. Before, such a camera was left alone.
- The update turns nothing off by itself on a camera where turning privacy off failed in an earlier version. If everything was turned on by hand since then, privacy is over. If only a part was, that part stays on, a notification names what is still off, and turning privacy off once more turns it on. If everything is still off, the camera stays private and one notification says that privacy could not be turned off.
- When nobody turned privacy off and only a restart cut it short in an earlier version (Frigate was missing for a few minutes after the start), the update makes the whole camera private again. If something was running, one notification says so and how to turn privacy off. If its time was over, nothing is turned off and privacy ends.
- Frigate can refuse a command to turn a part on, for example when that function is not enabled in its configuration. Such a part no longer keeps the whole camera private when privacy ends; a notification names it about a minute later.
- Someone can turn privacy on again while it is still ending: everything is told to go off at once, and nobody waits for Frigate. The button for it works in the same card too, in every size, for one camera and for all. The other buttons of a camera wait while it is being changed; the other cameras do not. For 0.7 seconds after "turn off" a second tap does not turn privacy on again, also when it has already ended; "all" then leaves out only that camera. If that request is cancelled before it could do anything, a notification says that privacy is still on.
- Only a request for at least as much privacy stops an end. When someone asks for a part (for example only detection) while full privacy is ending, the end is finished first and then only that part is paused. If the end fails, all of it stays private and the card says so.
- Adding time with `extend_privacy` while privacy is ending keeps it on. If the old end time has passed, the new time counts from now. Before, the request did nothing. "+15 min" is not shown when turning privacy off failed.
- Cameras are now changed side by side instead of one after another. One without an answer no longer holds up "for all", and privacy asked for during "resume all" is no longer ended by it. Requests to go2rtc's list of streams still go one at a time.
- One camera that does not answer no longer holds up schedules, checks and changes of the other cameras when privacy ends by its time or by a schedule.
- When Home Assistant restarts while privacy is ending, the end is finished after the start, also when it ended by its time or by a schedule and when the rest was just being turned on again after a manual change. If someone asked for privacy again just before the restart, or before the integration was loaded again, that request is carried out after the start with the time it asked for, unless someone says something newer first.
- Privacy turned off right after a start of Home Assistant waits until Frigate's entities are there, for household members too. Before, it could answer with an error, or leave everything off.
- When privacy is asked for before Frigate's entities are back after a start, everything that worked before works again at the end, also when the entities come back one by one.
- Loading the integration again and restarting Home Assistant leave no errors or warnings from the integration itself in the log. A real failure to store something is logged as an error.
- When Home Assistant restarts, or the integration is loaded again, while privacy is ending, a late "on" from Frigate that belongs to that end no longer ends the privacy asked for since then. Turning something on by hand in Home Assistant still does.
- A command sent while the integration is being loaded again or Home Assistant is stopping gets a plain answer in English or Polish: try again in a moment.
- When the integration is loaded again, it first lets the commands under way come to their end and turns nothing more off, so that everything it turned off is known afterwards.
- When the integration is removed while privacy is ending, everything that is still off is told to go on first, including Birdseye and Frigate notifications.
- When Frigate's configuration appears only after Home Assistant has started, Birdseye, Frigate notifications and the other functions controlled over MQTT are now read and turned on again at the end. One that cannot be confirmed is named in a notification. Turning on privacy for several cameras at once waits until these functions were read for all of them. Until the state of one is known, privacy is shown as not complete.
- Frigate notifications and live transcription are now also turned off when nobody has changed them since Frigate was set up. Frigate does not report them then, and before, they were left on.
- Every open card shows at once that privacy is ending, also on another device and when it ends by itself, so it can be turned on again there too. The device that asked for the end shows no error when someone else turns privacy on again meanwhile.
- On a tablet, three buttons in a row on the small card are no longer cut off in Polish.
- The last command given in Home Assistant wins, for each part of a camera, also right after a start and when Frigate answers late. When someone turned a part on, and then turned it off or asked for privacy, a late "on" from Frigate no longer ends privacy. A change made in Frigate itself within two minutes after privacy ended cannot be told apart from a late answer. An administrator's own request for privacy still does not extend privacy that is already on for only some functions.
- When you turn a paused part on in Home Assistant and Frigate needs several seconds to do it, this still counts as your own change, also when you turn it on through an area, a device, a label, a floor or a group, and when that part had not gone off yet.
- Privacy asked for at the very moment when a manual change ends it is no longer lost: the newer request counts.
- While Frigate's configuration is not loaded, privacy is shown as not complete, because the stream and some functions cannot be checked. It is finished once the configuration is there. When the configuration is loaded but does not contain the camera or the MQTT prefix, nothing waits for it.
- If the MQTT connection is lost for a moment, privacy is not called complete until the functions controlled over MQTT (for example Birdseye) are confirmed off. This now also holds when MQTT is not connected at the moment privacy is turned on.
- Trying again no longer forgets that a part was already confirmed off. If that part is unavailable, privacy does not end until it is back, so it is not left off.
- Complete privacy that was turned on in a version without the stream cut (for example 6.9.1) also gets its stream cut, once, after the update, as soon as Frigate's configuration is loaded.
- The optional notification says "Some camera functions are paused. The camera may still record." when the pause is not complete. After the end it says that everything was turned on again only when that is true; otherwise it asks you to check the camera in the card.
- Notifications are in plain English or Polish. When privacy ends because someone turned the camera or one of its functions on, the notification names the camera, what was turned on and what you can do.
- Repeating a request for full privacy never moves the end of a pause that already covers everything.
- When someone turns the camera or one of its paused functions on in Home Assistant, privacy ends within seconds: that stays on, and everything else returns to its state before privacy. Before, privacy ended and the rest stayed off. A change made in Frigate or over MQTT counts after it has stayed on for about 10 seconds.
- If the stream's source has a password written in plain text and go2rtc does not answer on resume, privacy ends anyway: the camera is turned on, the card explains what is missing, and the stream is restored once go2rtc answers or Frigate restarts. When a stream cannot be restored for another reason, the camera stays private and the card says so.
- The card of a household member updates as soon as privacy changes on another device.
- Long camera and group names keep their place in the schedule form on phones.
- With the household option off, a household member sees one short sentence in the card instead of setup steps and YAML. The helper and automation recipe for administrators is in the README.
- After pausing only the live view in the Frigate Privacy panel, the message says exactly that.
- On tablets the six tabs wrap into two even rows, so the first and last tab are no longer cut off in Polish. The small button and tile show a long name on two lines; a name that is still shortened shows in full as a tooltip.
- On a phone the wide button has at most two actions, "15 min" and "Resume", so the name and the state are whole. "Until <time>" is left out when there is no room for it.
- In Polish, the small card sizes say "Frigate stoi" while Frigate is stopped.
- On a phone there is space between **Enable privacy** and **Resume**.
- The sidebar panel stays where you scrolled it when the card refreshes.
- The State tab is readable again on tablets and wide screens while a camera has a recorded state.
- What privacy does and what may still be visible is now explained to household members in plain words. The other tabs, the period history and the messages no longer use technical terms either.
- Collapsed sections such as "Evidence" show their arrow, so it is visible that they open.
- Home Assistant no longer freezes when Frigate restarts. In a large home with 16 cameras it could stop responding for several minutes, both when Frigate went away and when it came back; with 3 cameras for a second or two.
- When you renamed Frigate's switches, the privacy entities of that camera now also become unavailable and available together with Frigate.

## 6.10.2 (2026-12-20)

- Add a persistent, independent **Live view in Frigate Privacy** scope (`live_view`). It closes and blocks this tool's own panel player, leaves recording and detection unchanged, can be combined with other scopes ("Also pause live view") and survives restarts. The preview does not reload when controls change.
- Add optional sound in the panel's native camera preview.
- Clarify the texts: "Camera off in Frigate", "Live view blocked in the Frigate Privacy panel", and that pausing a single camera does not stop the go2rtc restream.
- Remove unused `source_controls` data from the Home Assistant Store on load, without acting on it.
- What a pause does NOT block: the go2rtc restream (RTSP/WebRTC) still delivers video and audio to new and connected clients; camera entities used directly in Home Assistant; the Frigate panel and its own Live view. Only stopping the whole Frigate add-on stops go2rtc.

## 6.9.1 (2026-12-07)

- Tapping a button, tile or compact card opens the full card in a window and never enlarges the card in place. The window shows the card's name once, in its own header; the full card inside leaves out its title block and keeps the status. Focus stays in the window until it is closed, the page behind it cannot be used meanwhile, and focus returns to the card afterwards.
- Button and tile use the same icon circle, text sizes and shadow as a Bubble Card button.
- In the sidebar panel on a phone, or with the sidebar hidden, Home Assistant's toolbar with the menu button and the title is shown at the top; the card's own title is left out there, so the title appears once.
- On a phone or in a narrow column the six tabs wrap into two even rows (3 + 3) instead of the last tab being cut off; from about 700 px they stay on one line.
- The collapsed "How it works" help is one 44 px row, without the empty space below its title.
- Household members see the same read-only notice as before; no administrator control or privacy action is added for them.
- The shared card layout module is updated to 1.0.3.

## 6.9.0 (2026-12-06)

- New card sizes: `variant: button`, `tile`, `compact` or `full`. The small sizes show one summary, for example "2 of 3 paused · Until 22:15" or "All recording · Schedule 22:00", with an icon colored by state. Tapping opens the full card in a dialog.
- Quick actions on the small sizes for administrators: pause all for 15 or 30 min, resume all (with the same confirmation as the full card) and extend all timed pauses by 15 min. Household members see the summary read-only.
- `appearance: pill` makes a rounded button like a bubble-card button, with small "15 min", "30 min" and "Resume" buttons when the card is wide enough. Also new: `accent`, `icon`, `name`, `show_icon`, `show_name`, `show_state`, `show_header`, `tap_target`, `hold_action` and `double_tap_action`.
- Existing cards look exactly as before, including `compact: true`. Choosing a size in the editor keeps `compact: true`, so clearing the size brings back the earlier layout.
- The visual editor uses Home Assistant's own form: card size, appearance, quick actions and a camera picker.
- New entities on the Frigate Privacy device: "All cameras privacy" switch, "Cameras paused" and "Next privacy end" sensors, and a "Privacy problem" sensor.
- Entity icons follow the state (for example a crossed-out camera while privacy is on). Diagnostics can be downloaded for a support request; they contain counts and settings, not camera names or IDs.

## 6.8.2 (2026-12-06)

- Fix: a timed, scheduled or open-ended camera pause no longer ends early when Home Assistant restarts or the Frigate integration reloads. Right after start a Frigate camera briefly shows as streaming before Frigate reports its real state, and Frigate Privacy took that as someone turning the camera back on. For two minutes after Home Assistant starts, and after a Frigate camera or switch comes back from unavailable, Frigate Privacy now turns the camera's functions off again instead and keeps the pause and its end time.
- The minute check waits until Home Assistant has fully started, so cameras that are still loading are never treated as removed.

## 6.8.1 (2026-12-05)

- Fix: "Stop Frigate completely" now confirms the stop when the Supervisor reports the Frigate add-on as `error` after stopping it. Frigate 0.18 exits with a non-zero code when it is stopped, so the stop was shown as failed although Frigate was down. A stop saved as failed this way is corrected on the next readback and after a Home Assistant restart.

## 6.8.0 (2026-12-05)

- The Frigate processing scope also turns off supported GenAI object and review descriptions, Birdseye, Frigate notifications and live audio transcription. Each channel is shown per camera as supported, not supported or unknown, and counts as stopped only after Frigate confirms it.
- Resume restores only values the integration changed, and only if nobody changed them during the pause.
- After a Frigate restart or profile change an active pause is shown as partial, re-applied and checked again.
- Clearer wording per camera: which functions are confirmed stopped, when HA live view is blocked, and that the go2rtc restream and the camera's own stream or app may still send video and audio.
- New entities per camera: privacy enforced, privacy state and a default privacy scope used by the privacy switch and timer buttons.
- `pause_camera` accepts a `features` list and can return per-camera results; new read-only `get_status` action; new events, device triggers and logbook entries for paused, resumed, partial, failed and overridden.
- Fix: the privacy active sensor now uses its translated name and sits on the camera device. Its entity ID is unchanged.
- Action names and fields are translated (English and Polish). The primary button and status dot follow your theme colors.
- After a Frigate restart an incomplete re-apply is retried a few times, and Frigate's own camera state confirms the camera is still off while Home Assistant shows it as unavailable. Resume also accepts Frigate's camera state when the camera entity is briefly unavailable.
- Resume leaves a switch that was already off before the pause on if someone turned it on during the pause.
- A Frigate channel turned back on by someone during a pause ends the pause as overridden, like a switch.
- Privacy enforced stays off while any channel is unknown. `get_status` reports an overridden camera as overridden.
- Camera privacy switches and timer buttons become available after a Home Assistant restart without waiting for another privacy change.
- Using `stream_type` and `features` together is rejected with a translated validation message. An indefinite pause shows "No automatic resume deadline" once.
- New opt-in "Stop Frigate completely" (Home Assistant OS or Supervised with the Frigate add-on): stops the whole Frigate add-on, so the go2rtc restream and audio stop too, for every camera. Off by default; turn it on in the integration options. The camera's own app or stream is not affected. Choose 15 min, 30 min, 1 h or until started; a confirmation lists what stops.
- The hard stop counts as done only after the Supervisor reports the add-on as stopped or started. It survives a Home Assistant restart, starts Frigate when its time is up, retries a failed start and shows it as a problem with a notification.
- While Frigate is stopped this way the card shows "Frigate stopped by Frigate Privacy" with the remaining time and a Start Frigate button; camera privacy buttons and the live preview wait until Frigate runs again, and existing pauses are re-applied when it is back.
- New actions `stop_frigate` and `start_frigate`, sensors "Frigate hard stop active" and "Frigate hard stop problem", and events `ha_frigate_privacy_frigate_stopped`, `ha_frigate_privacy_frigate_started` and `ha_frigate_privacy_frigate_hard_stop_failed`. `get_status` includes the hard-stop state.
- Error messages from Frigate Privacy actions are translated everywhere, including API responses, automation traces and the log, not only in the UI.

## 6.7.0 (2026-12-04)

- New "Privacy for all" row at the top of the card, also in compact view: one tap pauses every camera shown by the card for 15 min, 30 min or 1 h (Frigate processing scope). Cameras that are already private keep their timer. "Resume all" asks for confirmation first.
- Schedules must now have at least one day and different start and end times. Before, the same start and end silently meant a full 24 hours, and clearing all days silently meant Monday to Friday. The card explains what to fix; schedules you saved earlier keep working.
- Household members without administrator rights now see how to get a privacy toggle: steps for the administrator and ready-to-copy YAML for a dashboard card and a trusted automation.
- Fix: for a user without administrator rights the card could stay on "Connecting" after the dashboard re-attached it, until some entity changed state. It now shows the administrator notice and the household steps right away.

## 6.6.0 (2026-11-25)

- Correct the v4.1.7 claim that full privacy stops live streaming: pausing Frigate does not stop go2rtc video or audio for new or existing clients. Rename the all scope and show this limitation in controls, schedules, results and onboarding.

- Add individually selectable recording, snapshot, object detection, motion, sound detection, review alert, review detection and camera-operation scopes while preserving the existing grouped scopes.
- Report unavailable or missing targets without claiming a confirmed pause; preserve a selected scope when camera capabilities change and block unsupported card actions.
- Show motion and review states per camera and distinguish sound detection from unknown go2rtc listening and recording audio.
- Clarify that Frigate camera OFF leaves go2rtc restreaming active, including video and audio for existing clients.

## 6.5.1 (2026-11-25)

- Show a best-effort count of related go2rtc streams and clearly distinguish HA camera state from external video and physical camera power.
- Keep stream configuration and aliases private; unavailable metadata is reported as unknown.

## 6.5.0 (2026-10-18)

- Keep camera selection, scope and duration drafts mounted so they do not disconnect active previews or replace focused controls.
- Add per-camera 15/30/60-minute actions and additive +15-minute extension that preserves the original scope and restoration evidence.
- Confirm card resume actions with camera names and the effect of ending privacy.
- Expose guarded privacy switches, timer buttons, deadline timestamps and a truthful last-outcome sensor through the existing integration.
- Add camera filters, visible/default tabs, help/support options and a compact camera tile in the visual card editor.
- Improve action contrast, native dark fields, one-line keyboard tab navigation, text sizes and collapsed user-specific help.

## 6.4.0 (2026-10-17)

- Show a short local privacy deadline, friendly remaining time and progress, with full timing evidence retained.
- Count partial/error cameras and jump to the affected camera without changing selection.
- Guide notification setup, display saved settings and offer an explicit generic test of the saved destination. Defaults, trusted-action permissions and camera control remain unchanged.
- Follow the HA profile and system time zone for readable history dates; distinguish repeated daylight-saving hours. Keep schedules in the explicitly labelled server time zone.
- Sort camera names naturally and add advisory CI checks without making them a release gate.

## 6.3.0 (2026-10-16)

- Show a separate server-derived deadline, remaining time, scope and action result under each camera. Expiry waits for the backend instead of claiming a successful resume.
- Keep confirmed, pending, partial, failed and unconfirmed camera results distinct, including mixed outcomes across a group. Show separate pause and resume evidence with verified target states.
- Give channel indicators semantic state colors in both themes, with text labels for on, off, idle, unknown, mixed and unavailable states.
- Expand Preview inside the camera tile using Home Assistant's native camera card, only on demand. Close it on toggle, camera change, navigation or authority loss; discard late loads and require an explicit retry after loading errors.
- Update countdown text without replacing controls or restarting a preview every second.
- Distinguish the original requested scope from a schedule extension. Keep evidence of an earlier Frigate camera entity pause, while retaining warnings about external streams.

## 6.2.0 (2026-10-13)

- Add administrator-only, server-stored privacy period history with per-channel outcomes, observed start/end times and bounded retention. Missing evidence and manual intervention remain explicit.
- Confirm camera actions and schedule changes against both the operation response and the refreshed integration state; partial and unconfirmed outcomes remain visible.
- Clear private state when the Home Assistant instance or account authority changes, and discard late results from previous contexts.
- Improve narrow layouts, all six navigation tabs, 44px controls and keyboard/editor focus without removing actions. Keep action text and result badges legible in both themes.
- Preserve the original recording and snapshot states through pause, resume and recovery; add regression coverage for every on/off combination.


## 6.1.0 (2026-10-07)

- Add separate video, recording, snapshot, detection and sound-detection indicators, with explicit unknown/unavailable states and the limits of sound detection.
- Add native HA options for optional notifications and their destination/events, including separate scheduled start/restoration. Use generic messages, deduplicate repeated state events, and isolate delivery failures from camera control.
- Add reusable dashboard button, script, automation and scene-bridge examples. Explicitly selected trusted HA automations/scripts can control privacy from their real running system context; revocation applies immediately to the next action.

- Show the administrator-permission or unavailable status when the integration state cannot be read, instead of claiming readiness above the access/error notice.
- Discard private schedule drafts and pending UI state when the user, connection or permissions change. Regaining access starts a fresh read; late responses from the previous identity are ignored.
- Preserve editing focus, text selection and draft input across background card renders; provide accessible names for schedule fields and selected weekdays.
- Remove only the integration-owned YAML frontend module on unload and preserve the runtime if its entity platforms refuse to unload.
- Clarify scope limits and that the existing privacy-active sensor indicates a transition record, including partial/error states, rather than proof that every camera channel is off.

- Keep persisted privacy pauses across Home Assistant restarts when a disabled Frigate camera reports `idle` with no ON_OFF feature. Treat only a genuinely re-enabled camera as a manual override; the startup scheduler must not erase the pause while Frigate remains off.
- Control Frigate `camera.*` through its working HA turn-on/turn-off actions in the Everything scope even though the integration advertises STREAM while on and no features while off. Verify `streaming` → `idle` on pause and `idle` → `streaming` on resume, including after a restart; preserve cameras that were off before the pause.
- Show current video entity, recording, and sound-detection states for each discovered camera. Open HA's native camera preview only after an administrator clicks Preview; screenshots remain synthetic.
- Wait up to two seconds for Frigate switch state events after service calls before reporting a readback mismatch, including pause extensions and resume. Fetch the full integration state after a card action so the camera list and channel status stay visible.
- Restore switches that were off before privacy when Frigate turns them on indirectly during resume; keep the pause in fail-safe state if restoration fails.
- Keep the full card visible while refreshing integration state; bound routine polling so Home Assistant state broadcasts cannot make the card blink or change height.
- Show the one-line support link only to administrators, with `show_support: false` and a remembered dismiss action.
- Register one storage-mode Lovelace resource and an administrator-only sidebar panel; preserve an existing HACS resource, refresh the owned resource on upgrade and remove owned UI entries on unload. YAML mode keeps the frontend fallback.
- Require Home Assistant 2025.2 for Lovelace resource and panel APIs.

## 6.0.0 (2026-09-01)

- Security: replaced all browser-owned compatibility, token, REST-config and direct
  entity/service control paths with admin-only integration WebSocket commands.
- Privacy: discovery and persisted resume targets now require Frigate-owned Entity
  Registry entries; unrelated suffix collisions fail closed.
- Reliability: added persisted per-camera transition intent, exact-target outcomes,
  terminal evidence, bounded retry metadata and crash-safe recovery.
- Reliability: cancellation during resume now completes a shielded privacy restore,
  persists fail-safe evidence, and only then propagates cancellation. Missing
  recovery targets block every automatic resume path.
- Persistence: Home Assistant Store writes are atomic/private and swallowed write
  failures are surfaced transactionally, with the in-memory snapshot rolled back.
- Idempotency: pause/resume use a bounded per-camera generation ledger, preventing
  delayed retries from reversing newer privacy decisions; schedule mutations use an
  atomic bounded operation ledger. Corrupt replay evidence and filter saturation
  fail closed before any camera or schedule side effect.
- Lifecycle: recovery waits for late Frigate entities without erasing exact targets,
  then converts permanently missing inputs into an isolated evidence-rich error.
  Scheduler-owned ticks, listeners, deadlines and startup grace callbacks are all
  cancelled on unload.
- Scheduling: overlapping windows use union coverage, manual deadlines cannot resume
  inside active schedule coverage, and deadline callbacks recompute local wall time.
- UI/UX: added truthful recovery gating, partial/error handling, per-target evidence,
  last verified terminal operations and a backend-owned safe retry action.
- UI/UX: increased base text, metadata, labels and action sizes; added relaxed line
  height, wider spacing and single-column narrow-card layouts so state evidence and
  schedules no longer render as compressed 11px text.
- Manual override: an external target re-enable is evidence, never authority. Both
  manual and scheduled pauses become truthful terminal `manual_override` records
  without enabling any additional target; unchanged schedule coverage is suppressed
  until that coverage ends.
- Privacy: operational logs no longer include camera/entity identifiers or target
  lists, and replay/storage failures return stable redacted error codes to the card.
- Tests: added adversarial regression coverage for permissions, stale retries,
  persistence failures, late discovery, missing targets, restart phases, overlap,
  lifecycle cleanup, XSS sinks, forbidden legacy paths and packaged-card parity.
- Documentation: regenerated light and dark screenshots from the exact current card
  with synthetic fixtures, source hashes, OCR privacy review and a tested manifest.

## 5.2.5 (2026-08-28)

- Isolation: Bento CSS is component-local in both frontend copies and cannot be captured from `window.HAToolsBentoCSS` by load order.
- Isolation: persistence is now card-local in both frontend copies, removing `window._haToolsPersistence` load-order coupling while retaining existing localStorage keys.
- Isolation: removed the last shared global escape-helper dependency from both frontend copies.
- Security: retained local String-before-escape behavior and byte-identical packaging.
- Tests: prevent future `window._haToolsEsc` coupling.

## 5.2.4 (2026-08-27)

- Isolation/performance: removed the shared injector that scanned the full document and open shadow roots, modified 21 unrelated HA Tools cards, registered global route listeners, and polled for five minutes.
- UX: first-run guidance and the support footer now render locally inside Frigate Privacy, survive normal card re-renders without observers, and keep the existing dismiss preference.
- Security consistency: scalar-normalized every value before HTML escaping so non-string camera data cannot bypass the card's sinks.
- Tests: added foreign-card isolation, observer, dismiss/re-render, support-footer, and hostile non-string runtime regressions.

## 5.2.3 (2026-08-21)

- Compatibility: raised the Home Assistant floor to 2024.7 for `StaticPathConfig`, `async_register_static_paths`, and the config-flow result type.
- Security consistency: refreshed the legacy root card from the packaged build so manual users receive the same escaping fixes as HACS users.

## 5.2.2 (2026-08-20)

- Security: the `pause_camera` and `resume_camera` services now fail closed unless the service-call context resolves to a Home Assistant administrator.
- Security: camera names, entity IDs, and editable schedule labels are escaped at HTML/attribute sinks; mojibake repair remains a separate, clearly named text transformation.
- Performance: the bundled-card file check now runs through Home Assistant's executor instead of blocking the event loop.

## 5.2.1 (2026-08-10)

- Fix: `VERSION` in `const.py` still read `5.1.0` in 5.2.0. That constant builds the card's cache-busting URL (`add_extra_js_url(... ?v={VERSION})`), so upgrading browsers would have kept serving the cached pre-5.2.0 card and none of the UX changes would have appeared. Version constants are now aligned across `const.py`, `manifest.json` and the card header. Use this release instead of 5.2.0.

## 5.2.0 (2026-08-10)

- **UX (clarity): one consistent interaction language across the whole card.** Controls now look like what they do, so nothing has to be discovered by clicking:
  - **Segmented chips** (What to pause, For how long, weekdays) = a *choice* that feeds the button below. They previously rendered as solid filled buttons, visually identical to the real action button, which made selections look like they had already done something.
  - **Switch** (Settings) = *applies immediately*.
  - **Plain checkbox** (schedule Repeat) = a form field, committed by Save.
  - **Filled button** = performs the action now. The Control tab has exactly one.
- Control tab: added a "Will pause: <cameras> / <stream type> / <duration>" summary plus an explicit note that the choices only take effect when the Pause button is pressed.
- Settings tab: notification changes are labelled "Changes apply immediately" and now confirm with a toast (previously they saved silently, with no feedback at all). Service and lead-time fields are disabled while notifications are off.
- Schedule tab: added a "Changes are only saved when you press Save" note and an "Unsaved changes" chip that appears as soon as the form is edited (revealed without a re-render, so typing never loses focus).
- The quick-duration choice is now remembered across reloads, exactly like the stream-type choice (previously only one of the two identical-looking rows persisted).
- Tab switching no longer depends on the History API succeeding (a blocked `replaceState` in a sandboxed/embedded context used to stop the tab from switching).

## 5.1.0 (2026-07-19)

UX clarity pass on the Control tab and Settings (no functional/entity changes):

- Header status badge now reflects **privacy state**, not the Frigate add-on process. It shows green "Recording" when cameras are live, amber "Privacy on" while a privacy pause is active, red "Stopped" when Frigate is down, and grey "Unknown" when the state can't be determined. Previously the badge could read "Running" (green) while the card's own privacy banner said privacy was active — a direct contradiction.
- Unified the pause flow. The quick-duration chips (15 min / 30 min / 1 h / 2 h) now **select** a duration and highlight the choice; they no longer start a pause on their own. A single primary button ("Pause for N min", label updates with the selection) is the one and only trigger, and it stays in sync with the custom-minutes field. Removes the previous two-competing-paths confusion where chips paused instantly while a separate button did too.
- Settings: the "Dashboard Integration" YAML / Bubble Card / automation snippets are now tucked inside a collapsed "How to add this card" disclosure, so the Settings tab opens compact instead of a wall of code.

## 5.0.11 (2026-07-18)

- Fix: cameras added to Frigate after this integration loads now get their `binary_sensor.<camera>_privacy_active` entity automatically. Previously entities were only created once at startup, so cameras discovered later (Frigate booting after HA, or a newly added camera) had no privacy sensor until a reload. Pause/resume already handled late cameras; this closes the gap for the sensors.

## 5.0.10 (2026-07-18)

- Docs: correct the stream-type values in the feature table (all / main / sub, not detect/record/all).

## 5.0.9 (2026-07-18)

- Fix (UI): the small accent dot before section titles no longer detaches from the title text (it was pushed to the opposite edge by the header's flex space-between); it is now pinned next to the title.

## 5.0.8 (2026-07-17)

- Fix (UI): responsive tab bar — tabs stretch to fill the card width and wrap on narrow layouts instead of being pinned to content width and clipped (shared HA Tools tab styling).

## 5.0.8 (2026-07-17)

- Fix (UI): responsive tab bar — tabs now stretch to fill the card width and wrap on narrow layouts instead of being pinned to content width and clipped (shared HA Tools tab styling; was `flex:none`+`width:fit-content`).

## 5.0.6 (2026-07-12)

- **Manual-override detection (rock-solid pause state).** When switches that a
  privacy pause turned off are re-enabled outside the integration (Frigate UI,
  HA dashboard, another automation), the pause no longer stays "active" as a
  phantom: manual pauses are cancelled (remaining switches restored, state
  cleared), scheduled windows are marked `overridden` (not re-applied against
  the user's choice). Both fire a `ha_frigate_privacy_pause_interrupted` event
  and create a persistent notification explaining what happened.
- Detection is instant (state listener on the paused switches) with a
  per-minute tick as backstop, and a 90 s grace period so MQTT/Frigate
  confirmation lag is never misread as an override.
- New pure helper `decide_manual_override` in `failsafe.py` + 4 unit tests.

## [5.0.5] - 2026-07-12

- Fix: pause-duration input is now clamped client-side to the server-accepted
  range (1-1440 min, matching `vol.Range` in `websocket_api.py`); out-of-range
  or non-numeric values are corrected and a clear error toast (EN/PL) is shown
  instead of a silent server rejection.
- Chore: aligned card JS version header with `manifest.json`/`const.py` (5.0.5).

## [5.0.4] - 2026-07-12

- Fix: the card now renders for non-admin Home Assistant users — read-only websocket
  commands (`list_cameras`, `get_schedules`, `get_state`) no longer require admin.
  Mutating commands (`set_schedule`, `pause_camera`, `resume_camera`) stay admin-only
  on purpose: disabling camera recording/detection is a privileged, security-relevant
  action, so non-admins get a view-only card.
- Chore: aligned `const.VERSION` (was stale at 5.0.1) with `manifest.json` (5.0.4).

## [5.0.3] - 2026-06-15

- Theme: dark/light now follows the active Home Assistant theme (luminance of --card-background-color) instead of OS prefers-color-scheme.


## [5.0.2] - 2026-06-15

- Theme: dark/light now follows the active Home Assistant theme (luminance of --card-background-color) instead of OS prefers-color-scheme.

## [5.0.1] - 2026-06-13

### Added
- getGridOptions() for correct sizing in HA sections (grid) layout.

## v5.0.0 — 2026-06-12

### Changed

- Migrated from a Lovelace-card-only HACS plugin to a full Home Assistant integration with a bundled card.
- Added config flow, WebSocket API, server-side schedule/paused-state storage, services, scheduler, and binary sensors.
- Added privacy-first fail-safe resume handling: failed or uncertain resume keeps cameras marked paused and creates a persistent notification.
- The bundled card migrates existing browser-local schedules to integration storage on first successful WebSocket connection, while the root card remains usable in legacy localStorage mode.

## v4.1.7 — 2026-05-18

### Fixed

- **Pause re-entrancy + immediate user feedback.** The Quick Pause / Custom Pause flow could feel unresponsive on first click — the first `_ensureHAHelpers()` call on a fresh session issues a `config/automation/config` WS update to register the auto-resume automation, which can take ~1-2s on a busy HA. While that promise was in flight nothing visible happened, so users hit the button again. Now: a `_pauseInFlight` guard short-circuits re-entrant clicks, and a toast (`⏳ Pausing…`) fires synchronously the moment the button is clicked.
- **Correction (6.6.0): this did not stop go2rtc streaming.** The `All` pause mode turns off the selected `camera.*` entity after disabling Frigate feature switches, and resume turns the camera entity back on before restoring switches. Timer-expiry and schedule automations include the same Frigate camera off/on behavior so it works without an open browser.

## v4.1.6 — 2026-05-18

### Added

- **Per-stream privacy mode.** New `What to pause` selector lets you choose which switches go off when you hit Quick pause:
  - **All** — full Frigate pipeline offline (every available switch). Previous v4.1.5 behaviour.
  - **Recording only (main)** — turns off `_recordings` + `_snapshots`; `_detect` / `_motion` / `_audio` keep running so motion / object detection still fire while no video is saved.
  - **Detection only (sub)** — turns off `_detect` / `_motion` / `_audio_detection` (or `_audio` on Frigate 0.14-0.16); recording the current stream continues passively.
- Stream type is persisted to `localStorage` and stored in the active privacy session, so resume restores exactly the subset that was paused (it no longer flips ON switches the user had intentionally left disabled).
- Timer-expiry auto-resume automation is rebuilt with the same stream-type filter, so server-side restore matches the pause.

### Notes

- Schedule windows (Schedule tab) keep the previous behaviour and still pause everything. Stream type for schedules is a follow-up enhancement.

## v4.1.5 — 2026-05-18

### Fixed

- **HACS reviewer concern.** Moved `_ensureHAHelpers()` (timer + input_text + resume-automation) out of the render loop and into the first user-initiated pause/schedule save. The render path is now stateless; HA-native helpers appear only when the user actually exercises a privacy action.

# Changelog — Frigate Privacy

## [4.1.3] - 2026-05-12

### Fixed
- Removed Google Fonts CDN @import (1 occurrence(s)); now uses system font stack with Inter as the preferred locally-installed face.
- Normalized bare `font-family: "Inter", sans-serif` declarations to a complete cross-platform system stack.
- Privacy section in README: claim now matches behaviour (no CDN dependencies).

All notable changes to **Frigate Privacy** are documented here.

## [4.0.0] - 2026-05-10

### Major
- **Split from `MacSiem/ha-tools` monorepo** into a dedicated standalone HACS plugin.
- Bundled Bento Design System CSS inline — no shared dependency required.
- Inlined `_haToolsEsc` XSS sanitizer.
- Persistence keys migrated to per-tool namespace `ha-frigate-privacy-…` (clean break — old data under `ha-tools-…` is **not** migrated automatically).
- Donation/support footer added to the panel.
- Cross-tool discovery banner removed; each tool stands on its own.

### Compatibility

- Home Assistant ≥ 2024.1.0
