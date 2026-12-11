# Operations

For administrators who run aTrain and need to know what it records.

## Event log

aTrain writes security-relevant events to a log in each user's profile. Nothing
sends this log anywhere. This is not a debug log. Each transcription keeps its own
`log.txt` with its steps. A debug mode is planned in
[#121](https://github.com/aTrainTranscription/aTrain/issues/121).

| Install             | File                                                                                  |
| ------------------- | ------------------------------------------------------------------------------------- |
| Windows (MSIX)      | `%LOCALAPPDATA%\Packages\<PackageFamilyName>\LocalCache\Local\aTrain\Logs\atrain.log` |
| Windows from source | `%LOCALAPPDATA%\aTrain\Logs\atrain.log`                                               |
| Linux (Flatpak)     | `~/.var/app/io.github.juergenfleiss.aTrain/.local/state/aTrain/log/atrain.log`        |
| Linux from source   | `~/.local/state/aTrain/log/atrain.log`                                                |
| macOS               | `~/Library/Logs/aTrain/atrain.log`                                                    |

Windows redirects what the MSIX writes under `%LOCALAPPDATA%` into the package
folder, so the file does not appear at the plain path. Uninstalling the MSIX
deletes the log with that folder. Microsoft
[documents one exception](https://learn.microsoft.com/en-us/windows/msix/desktop/desktop-to-uwp-behind-the-scenes):
a file that already exists under AppData, for example from a run from source, is
written in place and stays after uninstalling.

`aTrain start` and `aTrain init` write this log. The `aTrain_core` command line
does not.

### Format

One line per event: time with UTC offset, level, event name, then `key=value`
fields. Unhandled exceptions add an indented traceback below their line.

```
2026-12-03 10:09:54+0100 INFO server_starting version='1.5.0' native=False host='127.0.0.1' port=8140 allow_any_host=False
2026-12-03 10:10:28+0100 INFO model_download_started model='tiny' url='https://huggingface.co/aTrain-core/faster-whisper-tiny/tree/67ab6c7eafe6e9acff2eccdc14713d307d03a895'
2026-12-03 10:10:31+0100 INFO model_download_finished model='tiny' checksum='ok'
2026-12-03 10:10:32+0100 INFO model_download_started model='medium' url='https://huggingface.co/aTrain-core/faster-whisper-medium/tree/078ca51d83e03f67dac98af22e795bfec073c607'
2026-12-03 10:10:34+0100 INFO model_download_stopped model='medium'
2026-12-03 10:10:42+0100 INFO server_stopped
```

### Events

| Event                     | Fields                                                                                     |
| ------------------------- | ------------------------------------------------------------------------------------------ |
| `server_starting`         | version, native, host, port, allow_any_host; written before the server binds the port      |
| `server_stopped`          |                                                                                            |
| `server_failed`           | exit code; the server did not start, for example because the port is taken                 |
| `model_download_started`  | model, URL; a download from the Models page or by `aTrain init`                            |
| `model_download_finished` | model, `checksum='ok'`                                                                     |
| `model_download_stopped`  | model                                                                                      |
| `model_download_failed`   | model, error, `checksum='failed'` if the files did not match their checksums               |
| `unhandled_exception`     | error, traceback; also when an import fails at start                                       |

`model_download_stopped` does not always mean the stop button. Ctrl+C in
`aTrain init` writes it too. So does a worker process that died, for example for
lack of memory. When the app quits during a download, the event can follow
`server_stopped`.

When a model is missing, the transcription that needs it fetches it, for example
speaker detection after a first start without `aTrain init`. That download is not
logged yet.

### Personal data

Error messages and tracebacks can contain file paths and with them file names,
which often contain the name of the interviewee. To remove them, delete the log
files. Transcript text and the initial prompt are not logged.

The error of a failed download is logged without the query of the URLs in it. A
download link that the Hub could not reach has its signature there.

### Retention

The file rotates at 1 MB. aTrain keeps `atrain.log` and up to four older files
(`atrain.log.1` to `atrain.log.4`) and deletes anything older. There is no limit
by age.

Run one instance per user. Do not run `aTrain init` while the app is open. Two
running instances write to the same file. On Windows the rotation then fails
while the other instance holds the file open.
Once the file is full, new events are lost until one instance ends.
aTrain keeps running and the lines stay intact.
