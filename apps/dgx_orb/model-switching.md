# One Francis in Reply

The Orb is Francis’s desktop presence. Bolt, Qwen and Flash Next all receive the same identity, the current request and the same selection of earlier Reply exchanges. The current engine is a technical detail Francis can report when asked.

## Choosing a model

Right-click Francis and send one of these commands by itself in ordinary **Reply**. Your setting persists until you change it.

| Command | Effect |
| --- | --- |
| `/model` or `/models` | Show the setting and the last verified model reply when one has been recorded. |
| `/model auto` | Let Francis choose. This is the default. |
| `/model bolt` | Pin Nemotron 3.5 Bolt 74B. |
| `/model qwen` | Pin Qwen 3.8 27B. |
| `/model flash` | Pin Qwen 3.8 Flash Next 125B. |

“Switch to Qwen 27B”, “Use Flash Next” and “Switch back to Auto” also work. Commands stay visible in your conversation and are left out of the model’s history. A private card discussion or an answer to a question from Francis has its own input handling.

Auto uses local rules. Quick exchanges and simple movement requests usually use Bolt. Creative work on the Orb, design, planning and analysis can use Qwen. A deep dive or a request to reason carefully can use Flash Next. A brief follow-up like “What about the second one?” can inherit the task’s depth from the last four user turns. A change of subject gets a fresh choice. One model handles the entire turn, including any tool results.

## Continuity and privacy

Francis uses the existing local Reply conversation. A matching pending message lets him include up to 12 recent completed exchanges and four earlier matches, with a total limit of 12,000 UTF-8 bytes. He prioritizes relevant corrections, linked renames and the current objective, then puts the selected exchanges back in time order. A short follow-up can draw on the last topic. If the store cannot be verified, the window’s smaller recent context is used. Important decisions can still be recorded separately in Home.

Deleting an exchange removes it from future history selection. Any facts repeated in other retained exchanges can still appear. Reply does not maintain a second transcript. Home, Hive, Shadow and private card reviews keep their existing boundaries. Only the current request can authorize an action.

## How Francis gets ready

After a verified Auto reply, Francis can prepare one likely alternative locally while you read. Selecting a model starts preparing it immediately. Opening Reply by right-click can also start preparation. Opening the window and preparing a model never send a draft or generate a speculative answer. The new message and the selected history are supplied on every turn. A warm private model can reuse computation for identical leading tokens. Its prompt archive and slot management endpoint are disabled.

Private Bolt and Qwen can stay loaded together for up to two minutes after use when memory permits. Flash Next uses the private pool alone and expires after 45 seconds of inactivity. Memory pressure, stopping Francis or exiting the Reply process can end a warm session sooner. A cold load can still take several seconds. An already running shared Hermes Bolt can also be used and is left under Hermes control.

Private startup requires at least 48 GiB available for Bolt, 40 GiB for Qwen and 86 GiB for Flash Next. Preparing a predicted alternative requires an additional 16 GiB of headroom and never starts Flash Next. Auto can choose a smaller model if needed. A manual selection stays saved if it cannot fit. There is no cloud fallback, extra desktop access or automatic replay of failed actions.

## Measurements on one Spark during development

| Short test in ordinary Reply | Elapsed from Send to complete answer |
| --- | --- |
| Bolt starting cold | 5.87 s |
| First Qwen answer after a seven-second reading pause | 2.03 s |
| First Flash Next answer after selection and a 13-second reading pause | 2.58 s |
| Brief follow-ups using a loaded model with matching context | 0.49–0.83 s |

In the longer handoff test, sending immediately after choosing Flash Next took about 15 seconds. These are individual runs with synthetic prompts. A reading pause gives the Spark time to prepare and is excluded from the reply time.

## Reproducing the checks

Run the [offline test suite](README.md#try-it-locally) for routing, memory limits, conversation selection and cancellation. The [live timing scenario](tests/fluid.py) requires local model weights. Cold loading, long prompts and memory pressure can delay a reply.
