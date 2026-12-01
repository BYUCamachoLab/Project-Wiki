# Project Wiki JSON API (v1)

A small JSON API for scripts and AI assistants (for example the lab's Claude Code
skills). It can search, read, create, replace and append to pages.

## Authentication

1. Log in to your group and open **Wiki → API tokens** (`/<group>/api-tokens`).
2. Create a token. Choose **Read only** unless you need to edit pages.
3. Copy the token (`pw_...`). It is shown only once; only a hash is stored.
4. Send it on every request:

```
Authorization: Bearer pw_xxxxxxxx
```

A token acts as you. What it may do = your role in the group (Guest/User/Admin)
AND the token's scope (`read` or `write`). Demoting a user limits their tokens
immediately. Session cookies are ignored by the API.

Admins can also manage tokens from the server:

```bash
python manage.py create_token -u alice -l "bench PC" -s read -d 90
python manage.py list_tokens [-u alice]
python manage.py revoke_token -i <id>      # or: -u alice  (all of alice's tokens)
```

## Endpoints

Base URL: `https://<wiki host>/api/v1`. All responses are JSON. Errors are
`{"error": "..."}` with status 400, 401, 403, 404, 409 or 413.

| Method | Path | Needs | Description |
|---|---|---|---|
| GET | `/me` | read | Token owner, token scope, groups and roles |
| GET | `/<group>/search?q=…&limit=20&page=1` | read | Full-text search; results include a `snippet` |
| GET | `/<group>/pages?title=…&limit=100&page=1` | read | List pages, newest first; `title` = exact match |
| GET | `/<group>/pages/<id>[?comments=1]` | read | Page markdown (`md`), `current_version`, metadata |
| POST | `/<group>/pages` | write | Create: `{"title", "md", "parent_id"?}` → 201 |
| PUT | `/<group>/pages/<id>` | write | Replace: `{"md", "base_version"}` |
| POST | `/<group>/pages/<id>/append` | write | Append: `{"md"}` (adds a blank line first) |
| GET | `/<group>/changes` | read | Recently changed pages (up to 50) |

Page objects look like:

```json
{
  "id": "5b9dac0f2b11250dcbdd3929",
  "title": "Home",
  "url": "https://wiki.example.edu/CamachoLab/5b9dac0f2b11250dcbdd3929/page",
  "modified_on": "2026-11-20T14:03:11.120000",
  "modified_by": "alice",
  "current_version": 42,
  "md": "# Home\n...",
  "toc": "<div class=\"toc\">..."
}
```

### Notes

- **Line endings.** `md` is returned exactly as stored, which is CRLF for pages
  saved in the browser. On `PUT` and append, the server converts your markdown to
  the page's existing line-ending style, so history shows only the lines you
  changed. You can send either LF or CRLF.

- **No lost edits.** `PUT` needs the `current_version` you read. If someone saved
  in between, you get `409` with the new `current_version`; re-read, merge, retry.
- **Creating pages.** `409` on create means the title exists. Pages auto-created
  by a `[[link]]` are empty placeholders (`"empty": true` in the 409 body); fill
  them with `PUT`. With `parent_id`, the new page is placed under that page in the
  sidebar tree. Without it, it is listed as unplaced on the Structure page.
- **Wiki markdown** is the same as in the editor: `[[Page Title]]` links (and
  creates) pages, `[file:12]` / `[image:12]` embed uploads, `[@user]` mentions.
- Every write is recorded in page history under the token owner's name, exactly
  like an edit in the browser, and can be reverted from **History**.
- Limits: page markdown ≤ 500,000 characters; title ≤ 200 characters, no `[[`, `]]`
  or newlines; 10 active tokens per user.

## Example

```bash
export LABWIKI_URL=https://wiki.example.edu/api/v1 LABWIKI_GROUP=CamachoLab LABWIKI_TOKEN=pw_...
curl -s -H "Authorization: Bearer $LABWIKI_TOKEN" \
  "$LABWIKI_URL/$LABWIKI_GROUP/search?q=lumerical+license"
```
