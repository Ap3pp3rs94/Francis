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

The [live strip and recent outcomes](self-direction.md#live-activity-on-the-map) use a local, read-only map layer. The [attachment helper](map/attach.py) supports an existing Linux Orb renderer with the corresponding snapshot, inspector, zoom and label hooks. From `apps/dgx_orb`, substitute the path to the existing renderer.

```sh
/usr/bin/python3 -IB map/attach.py /path/to/activity_field.py ~/francis-map-review
```

The helper checks the renderer structure and stages three files in a new private folder. It refuses ambiguous or repeated hooks. Keep this copy private because the original renderer can include local settings. Back up the originals and verify the staged files with the host loader before installing. Put `francis_activity.py` and `francis_map_activity.py` beside the renderer first, then replace `activity_field.py` atomically. The pinned strip uses the existing map controls. Refreshes of the renderer alone can reuse imported support modules, so relaunch the map after changing an already loaded dependency.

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
