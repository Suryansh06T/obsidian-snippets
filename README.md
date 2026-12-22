# obsidian-snippets

**A fuzzy snippet picker for Obsidian on Wayland.**

`obsidian-snippets` scans a Markdown snippet note (and any notes it links to), shows your snippets in a [fuzzel](https://codeberg.org/dnkl/fuzzel) launcher, and pastes the selected snippet into the focused window with `wl-copy` + `wtype`. It is a single Python script with no third-party packages, built for an Obsidian + Hyprland/Sway workflow.

## Features

- **Fuzzel picker** with side-by-side previews (`key | first line…`) and a fixed terminal width.
- **Several ways to define snippets** — one-line `key :: value`, `{key}` multiline blocks, fenced blocks keyed by language/name, and whole-file `name snippet.md` notes.
- **Linked notes & embeds** — snippets are also collected from Obsidian wikilinks; at paste time, `[[note]]` and `![[note]]` inside snippet text are recursively expanded into the target note's content, with cycle detection.
- **Dynamic placeholders** — `{date}` is replaced with today's date (`YYYY-MM-DD`).
- **Fast cache** — parsed snippets are cached in `cache.json` and rebuilt when any processed file changes (`mtime` check).
- **Wayland-native paste** — copies to the clipboard with `wl-copy`, then sends `Ctrl+V` with `wtype` and shows a `notify-send` notification.
- **Vault-wide link resolution** — `[[Note Name]]`, `[[Folder/Note]]`, and absolute/`~` Markdown links all resolve against the vault.

## Requirements

- Linux with Wayland
- Python 3.10+
- [`fuzzel`](https://codeberg.org/dnkl/fuzzel)
- [`wl-clipboard`](https://github.com/bugaevc/wl-clipboard) (`wl-copy`)
- [`wtype`](https://github.com/atx/wtype)
- `libnotify` (`notify-send`)

On Arch Linux:

```bash
sudo pacman -S fuzzel wl-clipboard wtype libnotify
```

## Setup

```bash
git clone https://github.com/Suryansh06T/obsidian-snippets.git
cd obsidian-snippets
```

Point the script at your vault and snippet note (defaults: `~/Obsidian` and `~/Obsidian/snip.md`):

```bash
export OBSIDIAN_VAULT_DIR="$HOME/path/to/vault"
export SNIP_MD_PATH="$OBSIDIAN_VAULT_DIR/08 - Utility/snip.md"
python3 snip.py
```

Bind it to a hotkey in Hyprland (use an absolute path, because Hyprland started from a display manager may not have your shell's `PATH`):

```conf
bind = SUPER, V, exec, python3 /home/you/path/to/obsidian-snippets/snip.py
```

## Snippet syntax

Snippets are read from `SNIP_MD_PATH`. Any Obsidian note linked from it is parsed too, so you can split snippets across linked notes.

### One-line snippets

```markdown
sig :: Suryansh Thakur
mail :: suryansh.thakur.work@gmail.com
```

Leading bullets/numbers and bold/backtick formatting around the key are ignored:

```markdown
- **office** :: Room 101
1. `date` :: {date}
```

### Multiline snippets

Put the key in curly braces on its own line and close with `}`:

```markdown
{letter}

Dear Professor,

Best,
Suryansh

}
```

### Fenced snippets

An opening code fence with a key after it defines a snippet named after that key:

````markdown
```python
def energy(x):
    return 0.5 * x**2
```
````

### Whole-file snippets

Any parsed note whose filename is `<name> snippet.md` becomes a snippet called `<name>`. YAML frontmatter is stripped and the whole body is used.

For example, a linked note `Email snippet.md` becomes the snippet `Email`. To make it discoverable in the first place, link it from the main snippet note (`[[Email snippet]]`).

### Links and embeds

At paste time, any `[[wikilink]]` or `![[embed]]` inside the selected snippet is replaced by the target note's contents. Targets can be given as a bare note name (resolved against the vault), a vault-relative path, or an absolute/`~` path. Links inside expanded content are expanded recursively; circular embeds are reported as `[Circular Embed: …]` instead of looping forever.

Markdown file links to absolute or `~/...` paths are also followed while scanning for snippets.

### Dynamic values

`{date}` is replaced with the current date in `YYYY-MM-DD` format when the snippet is pasted.

## Files and logs

- `cache.json` — generated next to the script; safe to delete.
- `snip.log` — append-only log file next to the script.
- Both are gitignored.

## How it works

1. Parse `SNIP_MD_PATH` and recursively follow linked notes into a `{key: text}` map.
2. Cache the map with each source file's `mtime`; reuse it while nothing changed.
3. Format each entry as `key | preview` and ask `fuzzel` to pick one.
4. Expand embeds and `{date}` in the chosen snippet.
5. Copy with `wl-copy -n`, paste with `wtype` (`Ctrl+V`), and show a notification.

## License

MIT — see [LICENSE](LICENSE).
