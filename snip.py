#!/usr/bin/env python3
from __future__ import annotations

import re
import subprocess
import os
from datetime import datetime
import sys
import logging
import traceback
import time
import json

# --- Configuration ---
FILE_DIR = os.path.dirname(os.path.realpath(__file__))
# Obsidian vault directory and the main snippet note inside it.
# Override with OBSIDIAN_VAULT_DIR and SNIP_MD_PATH if your layout differs.
VAULT_DIR: str = os.path.expanduser(os.environ.get("OBSIDIAN_VAULT_DIR", "~/Obsidian"))
MD_PATH: str = os.path.expanduser(
    os.environ.get("SNIP_MD_PATH", os.path.join(VAULT_DIR, "snip.md"))
)
LOG_PATH: str = os.path.join(FILE_DIR, "snip.log")
CACHE_PATH: str = os.path.join(FILE_DIR, "cache.json")
FUZZEL_WIDTH: int = 120

# Setup Logging
logging.basicConfig(
    filename=LOG_PATH,
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)

# Type aliases for clarity
SnippetDict = dict[str, str]
FileSet = set[str]
PatternDict = dict[str, re.Pattern[str]]

# Global cache for the vault file index to avoid walking the directory multiple times
_VAULT_INDEX: dict[str, str] | None = None


def get_vault_index() -> dict[str, str]:
    """
    Lazily builds and returns a mapping of filenames to their absolute paths within the vault.
    Supports native Obsidian linking (finding files without specifying their folder path).
    """
    global _VAULT_INDEX
    if _VAULT_INDEX is not None:
        return _VAULT_INDEX

    _VAULT_INDEX = {}
    for root, _, files in os.walk(VAULT_DIR):
        for f in files:
            if f.endswith(".md"):
                full_path = os.path.join(root, f)
                base_name = f[:-3]  # Filename without .md
                _VAULT_INDEX[f] = full_path
                # If there are duplicate names in different folders, Obsidian typically uses
                # the first it finds or warns. We just overwrite, keeping the last visited.
                _VAULT_INDEX[base_name] = full_path
    return _VAULT_INDEX


def _compile_patterns() -> PatternDict:
    """Compile all regex patterns used for snippet parsing."""
    return {
        "single_line": re.compile(
            r"^\s*(?:(?:-|\d+\.)\s+)?\**`?([\w\-\.]+)`?\**\s*::\s*(.+)$"
        ),
        "curly_brace": re.compile(r"^\s*\{([\w\-\.]+)\}\s*$"),
        "md_link": re.compile(r"\[.*?\]\(((?:/|~/).*?\.md)\)"),
        "obs_link": re.compile(r"\[\[(.*?)\]\]"),
        "fenced_start": re.compile(r"^\s*```([\w\-\.]+)\s*$"),
    }


def _expand_markdown_links(
    line: str, files_to_process: list[str], processed_files: FileSet
) -> None:
    """Extract and queue Markdown file links from a line."""
    md_link_re = re.compile(r"\[.*?\]\(((?:/|~/).*?\.md)\)")
    for match in md_link_re.findall(line):
        expanded = os.path.expanduser(match)
        if expanded not in processed_files and expanded not in files_to_process:
            files_to_process.append(expanded)


def _expand_obsidian_links(
    line: str, files_to_process: list[str], processed_files: FileSet
) -> None:
    """Extract and queue Obsidian wiki-links from a line, supporting vault-wide search."""
    obs_link_re = re.compile(r"\[\[(.*?)\]\]")
    for match in obs_link_re.findall(line):
        # Strip alias (|) and heading/block references (# or ^)
        link_path = match.split("|")[0].split("#")[0].split("^")[0].strip()

        if not link_path:
            continue

        if link_path.startswith("/") or link_path.startswith("~/"):
            full_path = os.path.expanduser(link_path)
        else:
            # Use the vault index to resolve native obsidian links
            index = get_vault_index()
            full_path = index.get(link_path)
            if not full_path:
                full_path = index.get(link_path + ".md")

            # Fallback: Support exact paths relative to the vault (e.g., [[Folder/File]])
            # This restores functionality if the snippet notes are nested and explicitly linked
            if not full_path:
                temp_path = (
                    link_path if link_path.endswith(".md") else link_path + ".md"
                )
                potential_path = os.path.join(VAULT_DIR, temp_path)
                if os.path.exists(potential_path):
                    full_path = potential_path

        if (
            full_path
            and full_path not in processed_files
            and full_path not in files_to_process
        ):
            files_to_process.append(full_path)


def _process_fenced_code_block(
    line: str,
    in_code_block: bool,
    tracking_fenced_snippet: bool,
    tracking_curly_brace_snippet: bool,
    current_key: str | None,
    current_value_lines: list[str],
    snippets: SnippetDict,
) -> tuple[bool, str | None, list[str], bool]:
    """Handle fenced code block start/end and snippet tracking."""
    fenced_start_match = re.match(r"^\s*```([\w\-\.]+)\s*$", line)

    if in_code_block:
        # Exiting code block
        if current_key and tracking_fenced_snippet:
            snippets[current_key] = "".join(current_value_lines).strip()
        return False, None, [], False
    else:
        # Entering code block
        if fenced_start_match:
            if (
                current_key
                and not tracking_fenced_snippet
                and not tracking_curly_brace_snippet
            ):
                snippets[current_key] = "".join(current_value_lines).strip()
            new_key = fenced_start_match.group(1).strip()
            return True, new_key, [], True
        return True, current_key, current_value_lines, False


def parse_snippets() -> tuple[SnippetDict, FileSet]:
    """Parses snippets from the Markdown file and any linked paths."""
    files_to_process: list[str] = [MD_PATH]
    processed_files: FileSet = set()
    snippets: SnippetDict = {}
    patterns = _compile_patterns()

    while files_to_process:
        current_file = files_to_process.pop(0)
        current_file = os.path.expanduser(current_file)

        if current_file in processed_files:
            continue

        processed_files.add(current_file)

        if not os.path.exists(current_file):
            logging.warning(f"Markdown file not found at {current_file}")
            if current_file == os.path.expanduser(MD_PATH) and not snippets:
                return {
                    "example": "This is a test snippet.",
                    "date": "{date}",
                }, processed_files
            continue

        # FEATURE 1: Check if the file is a whole-file "{name} snippet"
        basename = os.path.basename(current_file)
        if basename.lower().endswith(" snippet.md"):
            # Exclude " snippet.md" (11 chars) to use as the snippet key
            key = basename[:-11].strip()
            try:
                with open(current_file, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()

                # Strip Obsidian YAML frontmatter
                content = re.sub(
                    r"^---\n.*?\n---(?:\n|$)", "", content, flags=re.DOTALL
                ).lstrip()
                snippets[key] = content

                # Expand links inside the file so snippet discovery stays recursive
                for line in content.splitlines():
                    _expand_markdown_links(line, files_to_process, processed_files)
                    _expand_obsidian_links(line, files_to_process, processed_files)

            except Exception as e:
                logging.error(
                    f"Error processing whole-file snippet {current_file}: {e}"
                )

            # Skip line-by-line parsing for this file
            continue

        # Normal line-by-line parsing
        current_key: str | None = None
        current_value_lines: list[str] = []
        in_code_block: bool = False
        tracking_fenced_snippet: bool = False
        tracking_curly_brace_snippet: bool = False

        try:
            with open(current_file, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        # Queue linked files
                        _expand_markdown_links(line, files_to_process, processed_files)
                        _expand_obsidian_links(line, files_to_process, processed_files)

                        # Fenced code block handling
                        if line.strip().startswith("```"):
                            (
                                in_code_block,
                                current_key,
                                current_value_lines,
                                tracking_fenced_snippet,
                            ) = _process_fenced_code_block(
                                line,
                                in_code_block,
                                tracking_fenced_snippet,
                                tracking_curly_brace_snippet,
                                current_key,
                                current_value_lines,
                                snippets,
                            )
                            continue

                        # Curly-brace closing
                        if not in_code_block and line.strip() == "}":
                            if tracking_curly_brace_snippet and current_key:
                                snippets[current_key] = "".join(
                                    current_value_lines
                                ).strip()
                                (
                                    current_key,
                                    current_value_lines,
                                    tracking_curly_brace_snippet,
                                ) = (None, [], False)
                            continue

                        # Inside code block: only accumulate if tracking fenced snippet
                        if in_code_block:
                            if tracking_fenced_snippet:
                                current_value_lines.append(line)
                            continue

                        # Check for curly-brace multiline start
                        curly_match = patterns["curly_brace"].match(line)
                        if curly_match:
                            if current_key:
                                snippets[current_key] = "".join(
                                    current_value_lines
                                ).strip()
                            current_key = curly_match.group(1).strip()
                            current_value_lines = []
                            tracking_curly_brace_snippet, tracking_fenced_snippet = (
                                True,
                                False,
                            )
                            continue

                        # Check for single-line snippet
                        sl_match = patterns["single_line"].match(line)
                        if sl_match:
                            if current_key:
                                snippets[current_key] = "".join(
                                    current_value_lines
                                ).strip()
                                current_key, current_value_lines = None, []
                                (
                                    tracking_fenced_snippet,
                                    tracking_curly_brace_snippet,
                                ) = (False, False)
                            key, val = (
                                sl_match.group(1).strip(),
                                sl_match.group(2).strip(),
                            )
                            snippets[key] = val
                        elif current_key is not None:
                            current_value_lines.append(line)

                    except Exception as line_error:
                        # Isolate line-by-line errors so one bad match doesn't kill the parser
                        logging.error(
                            f"Error parsing line in {current_file}: {line_error}"
                        )
                        continue

            # Save the last snippet
            if current_key:
                snippets[current_key] = "".join(current_value_lines).strip()

        except Exception as e:
            logging.error(f"Markdown File Open Error in {current_file}: {e}")

    return snippets, processed_files


def load_snippets() -> SnippetDict:
    """Handles caching logic to prevent unnecessary file parsing on every run."""
    try:
        # Try loading the cache
        if os.path.exists(CACHE_PATH):
            with open(CACHE_PATH, "r") as f:
                cache = json.load(f)

            cache_valid = True
            # Check if any previously processed file has been modified or deleted
            for filepath, cached_mtime in cache.get("files", {}).items():
                if (
                    not os.path.exists(filepath)
                    or os.path.getmtime(filepath) > cached_mtime
                ):
                    cache_valid = False
                    break

            if cache_valid:
                loaded_snippets = cache.get("snippets", {})
                # Force rebuild if the cache exists but is completely empty (poisoned cache state)
                if loaded_snippets:
                    logging.info("Loaded snippets from fast cache.")
                    return loaded_snippets
                else:
                    logging.info(
                        "Cache is valid but empty. Forcing rebuild and purging old cache..."
                    )
                    try:
                        os.remove(CACHE_PATH)
                    except OSError:
                        pass

    except Exception as e:
        logging.warning(f"Failed to load cache: {e}")

    # If cache is invalid or missing, parse everything from scratch
    logging.info("Cache invalid or missing. Rebuilding snippet index...")
    snippets, processed_files = parse_snippets()

    # Save the new cache
    try:
        cache_data = {
            "files": {
                f: os.path.getmtime(f) for f in processed_files if os.path.exists(f)
            },
            "snippets": snippets,
        }
        with open(CACHE_PATH, "w") as f:
            json.dump(cache_data, f)
    except Exception as e:
        logging.error(f"Failed to write cache: {e}")

    return snippets


def process_embeds(text: str, visited: set[str] | None = None) -> str:
    """
    Recursively finds standard [[link]] and ![[link]] syntax and replaces it
    with the contents of the linked file. Utilizes loop detection to prevent
    infinite recursion on circular embeds.
    """
    if visited is None:
        visited = set()

    # FEATURE 2: Optional "!" catches both [[link]] and ![[link]]
    embed_re = re.compile(r"!?\[\[(.*?)\]\]")

    def replacer(match: re.Match) -> str:
        # Strip alias (|) and heading/block references (# or ^)
        link_core = match.group(1).split("|")[0].split("#")[0].split("^")[0].strip()

        if not link_core:
            return match.group(0)

        if link_core.startswith("/") or link_core.startswith("~/"):
            filepath = os.path.expanduser(link_core)
        else:
            index = get_vault_index()
            filepath = index.get(link_core)
            if not filepath:
                filepath = index.get(link_core + ".md")

            # Fallback: Support exact paths relative to the vault
            if not filepath:
                temp_path = (
                    link_core if link_core.endswith(".md") else link_core + ".md"
                )
                potential_path = os.path.join(VAULT_DIR, temp_path)
                if os.path.exists(potential_path):
                    filepath = potential_path

        if not filepath or not os.path.exists(filepath):
            logging.warning(f"Embed target not found: {link_core}")
            return match.group(0)

        if filepath in visited:
            logging.warning(f"Circular embed detected: {filepath}")
            return f"[Circular Embed: {link_core}]"

        visited.add(filepath)
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                content = f.read().strip()
            # Recursively resolve embeds inside the newly fetched content
            content = process_embeds(content, visited)
        except Exception as e:
            logging.error(f"Failed to read embed {filepath}: {e}")
            content = match.group(0)
        finally:
            # Remove from visited set after processing to allow valid sibling re-embeds
            visited.remove(filepath)

        return content

    return embed_re.sub(replacer, text)


def process_dynamic_variables(text: str) -> str:
    """Process dynamic placeholders like {date}."""
    if "{date}" in text:
        text = text.replace("{date}", datetime.now().strftime("%Y-%m-%d"))
    return text


def send_notification(summary: str, body: str, urgency: str = "normal") -> None:
    """Sends a system notification."""
    try:
        subprocess.run(["notify-send", "-u", urgency, summary, body])
    except FileNotFoundError:
        pass


def copy_to_clipboard(text: str) -> bool:
    """Copies text to clipboard using wl-copy (Wayland)."""
    try:
        subprocess.run(["wl-copy", "-n"], input=text.encode("utf-8"), check=True)
        return True
    except FileNotFoundError:
        logging.error("wl-copy not found.")
        send_notification(
            "Error", "wl-copy not found. Install wl-clipboard.", "critical"
        )
        return False
    except subprocess.CalledProcessError as e:
        logging.error(f"Clipboard copy failed: {e}")
        return False


def auto_paste() -> bool:
    """Simulates a paste action using wtype."""
    try:
        # Buffer time for Wayland compositor to refocus the previous window
        time.sleep(0.1)
        subprocess.run(["wtype", "-M", "ctrl", "-k", "v", "-m", "ctrl"], check=True)
        return True
    except FileNotFoundError:
        logging.error("wtype not found.")
        send_notification("Error", "wtype not found. Install wtype.", "critical")
        return False
    except subprocess.CalledProcessError as e:
        logging.error(f"Auto-paste failed: {e}")
        return False


def main() -> None:
    """Main entry point for the snippet application."""
    snippets = load_snippets()

    if not snippets:
        send_notification("Error", "No snippets found in Markdown file.")
        return

    # --- Formatting for Side-by-Side Display ---
    keys = list(snippets.keys())
    max_key_len = max(len(k) for k in keys) if keys else 10
    pad_len = max_key_len + 4
    separator = " | "

    available_preview_width = FUZZEL_WIDTH - pad_len - len(separator) - 2
    if available_preview_width < 10:
        available_preview_width = 10

    display_lines = []

    for k, v in snippets.items():
        v_preview = v.replace("\n", " ⏎ ")
        if len(v_preview) > available_preview_width:
            v_preview = v_preview[: available_preview_width - 3] + "..."

        line = f"{k:<{pad_len}}{separator}{v_preview}"
        display_lines.append(line)

    options = "\n".join(display_lines)

    # --- Run Fuzzel ---
    try:
        result = subprocess.run(
            [
                "fuzzel",
                "-d",
                "-p",
                "Snippets > ",
                "--width",
                str(FUZZEL_WIDTH),
                "--lines",
                "15",
            ],
            input=options.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError:
        logging.critical("Fuzzel executable not found.")
        sys.exit(1)

    selected_line = result.stdout.decode("utf-8").strip()

    if not selected_line:
        logging.info("User cancelled selection.")
        sys.exit(0)

    # --- Parse the Selection ---
    try:
        key_part = selected_line.split(separator, 1)[0].strip()

        if key_part in snippets:
            content = snippets[key_part]

            # 1. Expand recursive embeds (![[link]] and [[link]])
            final_content = process_embeds(content)

            # 2. Expand dynamic placeholders ({date})
            final_content = process_dynamic_variables(final_content)

            if copy_to_clipboard(final_content):
                logging.info(f"Copied: {key_part}")
                auto_paste()

                preview = (
                    (final_content[:30] + "..")
                    if len(final_content) > 30
                    else final_content
                )
                send_notification("Pasted Snippet", f"{key_part}:\n{preview}")
        else:
            logging.warning(f"Key '{key_part}' not found.")
            send_notification("Error", "Snippet key lookup failed.", "critical")

    except Exception as e:
        logging.error(f"Error parsing selection: {e}")
        send_notification("Error", "Failed to process selection.", "critical")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        error_msg = traceback.format_exc()
        logging.critical("Unhandled Exception:\n%s", error_msg)
        sys.exit(1)
