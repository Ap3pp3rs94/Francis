# Francis on DGX Spark

[Map activity](self-direction.md#live-activity-on-the-map) · [Model switching](model-switching.md) · [Self-direction and business tools](self-direction.md) · [Offline report builder](release-handoff-builder.html)

The Linux desktop companion uses the same Francis identity and Reply conversation across local models. The desktop review can suggest an objective from verified work and recheck local ATOM evidence while idle. Ask **“What changed your mind?”** for the latest [independent review](self-direction.md#independent-judgment). The operator retains control over model selection and any external action.

## Try it locally

On Linux with Bash and Python 3.12 at `/usr/bin/python3`, run this from the repository root.

```sh
bash apps/dgx_orb/tests/run.sh
```

This runs isolated tests and scenario dry runs with a disposable home. The [release handoff builder](release-handoff-builder.html) also works independently. Open the downloaded HTML in a browser, choose **Load example**, edit the release checks and save Markdown or print a PDF. Closing the tab discards the form.

## Activity map integration

The main graph shows the [capability in use](self-direction.md#live-activity-on-the-map) automatically. **Capabilities** highlights groups in place. Choose a blue ring to browse its members or open **Live activity** for concurrent work.

The [Orb and map](self-direction.md#live-activity-on-the-map) respond to local work while visible. From `apps/dgx_orb`, use the [attachment helper](map/attach.py) with an unmodified copy of the compatible Linux Orb renderer. For an upgrade, start from the backup made before adding map activity.

```sh
/usr/bin/python3 -IB map/attach.py /path/to/activity_field.py ~/francis-map-review
```

The helper checks the renderer structure and stages the renderer and its support modules in a new private folder. It refuses ambiguous or repeated hooks. Back up the originals and verify the staged files with the host loader. Install all support modules beside the renderer first, then replace `activity_field.py` atomically. Install the matching Reply candidate modules as a set. The running conversation window needs a relaunch to pick up the chat and status changes. Open **Find → Live activity** on the main map.

For live capability names, the clickable strip and six inspector tabs, stage the original, unmodified shell separately using the [shell helper](map/attach_control.py). A renderer-only installation supports navigation through Find and updates lane highlights on the slower graph snapshot clock.

```sh
/usr/bin/python3 -IB map/attach_control.py /path/to/linux_orb_galaxy.py ~/francis-map-controls
```

For a customized bridge, each copy of `francis_capabilities.py` can have an identical adjacent `francis_capability_tools.json`. This optional, owner-only file (mode `0600`) holds a JSON array of additional `orb_` names from the local bridge. Keep it outside the repository. The file supplies display labels only. The bridge still decides which tools are available and permitted.

Keep both staging folders private. The original files can include local settings. Back up, review and install the staged shell separately. Relaunch the Orb normally to load shell changes and any previously imported dependencies. Neither helper starts or stops a process.

## Life journal

With the matching Orb map and Reply modules installed, the optional [life journal](self-direction.md#life-journal) can run between chats. The user service expects the bridge in `~/.local/share/francis/orb-desktop-bridge/candidate`. From `apps/dgx_orb`, on a configured Spark, run

```sh
install -Dm600 services/francis-life-journal.service ~/.config/systemd/user/francis-life-journal.service
systemctl --user daemon-reload
systemctl --user enable --now francis-life-journal.service
```

Send `/life start` in Reply and open **Map → Find → Life journal**. Starting the service alone does not enable reviews. The local worker needs a fresh Orb and yields to chat. Use `/life pause` to pause or `systemctl --user disable --now francis-life-journal.service` to stop the service. Both leave the journal in `~/.local/share/francis/life-journal`.

### Private work and recovery

Send `/life work on` to allow the [bounded checks](self-direction.md#life-journal) and owner-only Markdown files in the journal’s `work` directory. With Reply context enabled, new verified findings can appear directly in the local inbox. Use `/life work off` to stop this work. Empty windows produce no events.

An optional second copy uses the system Python package `cryptography` and a separately mounted filesystem supporting hard links. Provision a fresh random 32-byte `archive.key` and an `archive.json` file in the private journal directory, both mode 0600. The JSON has two fields, `mount` with the absolute canonical mount path and `volume` with a random 32-digit hexadecimal marker. Put that marker in `Francis/archive-v1/volume.id` on the mounted drive. The worker never creates a mount point. It verifies the marker and authenticates the encrypted copy after publication. A disconnected or unsuitable drive leaves the local original available. Archive file counts and filesystem timestamps are visible on the drive.

Keep the key, configuration and private `recovery` records separate from the drive. The archive reader accepts a saved recovery record and returns bytes only after authentication and digest verification. Keep all runtime data out of Git.

### Nightly practice

[Reply and Life journal](self-direction.md#nightly-practice) share the results of local practice. Install the candidate and map support files together. Restart the idle journal watcher after an upgrade. The watcher shares a short-lived summary of lesson categories, counts, scores, decisions and the next review identifier with the same user's local map. The map reads it in the background and discards stale data. Chat text and private brief contents stay out of that channel.

On a configured Spark with an active journal, private work and chat context, install the user timer from this folder.

```sh
install -Dm600 services/francis-nightly.service ~/.config/systemd/user/francis-nightly.service
install -Dm600 services/francis-nightly.timer ~/.config/systemd/user/francis-nightly.timer
systemctl --user daemon-reload
systemctl --user enable francis-nightly.timer
systemctl --user restart francis-nightly.timer
```

Use `/life learning on` in Reply to [enable nightly practice](self-direction.md#nightly-practice). The first report is due the following morning. Keep the Spark awake and signed in with Francis running in Auto. The timer checks about 15 seconds after the previous worker exits, with a two-minute calendar fallback. A check outside an eligible window does no inference. Use `/life learning off` to pause this routine or `systemctl --user disable --now francis-nightly.timer` to remove its schedule.

For [ongoing practice and DGX checks](self-direction.md#ongoing-practice-and-system-checks), use `/life learning always` after enabling nightly learning. Ask **“What are you learning right now?”** or **“How is the DGX doing?”** Follow a skill on the map to its observed result and next goal. Use `/life goals` for the matching record in Reply. The map distinguishes saved results from live activity. Use `/life learning nights` for scheduled lessons alone. The learning controls and private measurements stay local.

[Optional coaching](self-direction.md#coaching-from-practice-scores) requires explicit opt-in with `/life coach on` and a separate check in Codex. The helper `candidate/francis_coach.py` accepts `--request` to read an eligible aggregate problem and `--suggest TICKET v1.ABC` for a suggestion, where A, B and C are distinct digits from 0 to 5. They select the first detail, second detail, association, second pass, scope or original evidence, respectively. Run it with `/usr/bin/python3 -IB`. The helper never initiates a remote call.

### One day of capability practice

With the nightly timer enabled, request a [daytime session](self-direction.md#daytime-capability-practice) for the current local date between 7 AM and 5 PM. Use the installed candidate's worker.

```sh
/usr/bin/python3 -IB ~/.local/share/francis/orb-desktop-bridge/candidate/francis_practice_worker.py --daytime "$(date +%F)"
```

The timer handles the next idle check. Requesting the same date again preserves saved rounds. The session stops taking new exercises at 5 PM. Turning learning off cancels a pending daytime session. The overnight plan is independent.

### Live update tracking

Wrap each actual operation from this folder in `/usr/bin/python3 -IB track.py`. Use `test -- COMMAND`, `install -- COMMAND` and `push -- COMMAND` for their respective processes. Use `verify FULL_COMMIT INSTALLED_RENDERER -- CHECK_COMMAND` with an installation check that compares deployed source and live renderer status. Use `remote FULL_COMMIT` to compare the exact remote main revision. The wrapper never initiates a push on its own. An untracked operation produces no progress receipt. A failed, interrupted or expired step cannot set a successful revision.

## Desktop integration

`candidate/` contains the Reply, Home and review modules for an existing DGX Orb desktop bridge. Its modules import one another from the same directory. [Stage and verify a source copy](install.py) in a new private directory before integrating with a host.

```sh
cd apps/dgx_orb
/usr/bin/python3 -IB install.py install ~/francis-orb-review
/usr/bin/python3 -IB install.py check ~/francis-orb-review
```

The staging command refuses an existing destination. It does not start processes, install models or change a running desktop. Keep the original bridge and its backups when moving local changes between versions. Review machine-specific integrations before deployment.

The full desktop uses Ubuntu on Xorg, GTK 3 with PyGObject and Cairo, a user systemd session, Hermes, a configured Francis profile, an existing Orb renderer and a local desktop bridge. Speech, Hive, the sign-in helper and desktop action providers depend on separately configured services. The public source uses the login account for host tool paths and omits personal board aliases and private design integrations. It excludes local state, credentials and weights.

- [Model files and engine checks](candidate/francis_private_model.py) define the supported GGUF names, split sizes and ARM64 CUDA llama.cpp binary under `~/.hermes`.
- [Reply transport](candidate/orb_message_surface.py) and [Bolt](candidate/francis_bolt.py) define the Python environments on a configured host.
- [Home](candidate/francis_home.py) can read the existing desktop pair with `--health --check`. A source checkout alone does not supply that pair.
- [The offline runner](tests/run.sh) avoids real inference. In a configured environment, run a scenario such as `/usr/bin/python3 -IB tests/direction_live.py --live --blank` to exercise actual local models. Other opt-in scenarios cover [independent judgment](tests/judgment_live.py), [handoffs](tests/one_francis.py), [latency](tests/fluid.py), [deletion](tests/forget_warm.py) and [a private venture and simulated transactions](tests/offer_live.py). These checks can use substantial GPU memory.

The prototype and simulations provide no payment, customer outreach, publishing or brokerage connection.
