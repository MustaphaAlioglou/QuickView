# Preview Plugins

A preview plugin assigns a file extension to a QuickView reader. For example, a tool might store JSON documents as `.qvnote` files. The [sample plugin](../examples/plugins/qvnote.json) opens those documents in **Tree** and lets you switch to **Source**. It leaves the desktop's default application unchanged.

## Try the Sample

From the QuickView checkout, run

```sh
plugins="${XDG_CONFIG_HOME:-$HOME/.config}/quickview/plugins"
mkdir -p -m 700 "$plugins"
(
    umask 077
    cp -n docs/examples/plugins/qvnote.json "$plugins/qvnote.json"
)
sample=$(mktemp --suffix=.qvnote)
printf '%s\n' '{"name":"QuickView","pages":[1,2]}' > "$sample"
./bin/quickview "$sample"
```

Close the preview and remove the sample with `rm "$sample"`. To disable the plugin, change `enabled` to `false` in the installed manifest. Reopen the file to pick up the change.

## Add a Format

Name the manifest after the last extension in lowercase without its dot. For example, `notes.QVNOTE` uses `qvnote.json`. Choose a reader that understands the actual file contents.

| Reader | Contents |
| --- | --- |
| `archive` | ZIP, TAR or another supported archive |
| `csv` | Delimited text |
| `image` | An image supported by the installed decoders |
| `json` | JSON data |
| `pdf` | PDF pages |
| `text` | Plain text or source code |

Use exactly two fields, as in the sample.

```json
{"enabled": true, "reader": "json"}
```

QuickView accepts UTF-8 manifests up to 4 KiB. Use 1–64 ASCII letters or digits for extensions, with `_`, `+` and `-` also allowed after the first character. Your account must own both the plugins directory and the manifest. Neither can be a symbolic link or writable by the group or others.

QuickView ignores malformed or disabled plugins and uses its usual file detection. Plugins cannot run commands, import code or install decoders. They reuse the existing preview workers and their size limits. QuickView never searches the previewed folder for plugins.
