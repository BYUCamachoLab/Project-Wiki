"""JSON API for scripts and AI assistants.

Authentication: `Authorization: Bearer pw_...` using a personal API token
(created at /<group>/api-tokens). Session cookies are ignored here, so the
API is not exposed to cross-site request forgery from a logged-in browser.

All endpoints live under /api/v1. See docs/API.md for the full reference.
"""
import re
from datetime import datetime
from functools import wraps

from bson import ObjectId
from flask import g, jsonify, request, url_for
from mongoengine.context_managers import switch_db

from . import api
from ..models import Permission, WikiApiToken, WikiCache, WikiGroup, WikiPage, roles
from ..main.views import save_page_content, _add_pages_to_tree

MAX_MD_CHARS = 500000
MAX_TITLE_CHARS = 200
SNIPPET_RADIUS = 160


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

class ApiError(Exception):
    def __init__(self, status, message, **extra):
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra


@api.errorhandler(ApiError)
def _handle_api_error(e):
    body = {'error': e.message}
    body.update(e.extra)
    return jsonify(body), e.status


def _set_current_user(user):
    """Make `flask_login.current_user` return `user` for this request only,
    without creating a session cookie. Works with old and new Flask-Login."""
    g._login_user = user  # Flask-Login >= 0.6
    try:  # Flask-Login < 0.6 (this project pins 0.4.0)
        from flask import _request_ctx_stack
        _request_ctx_stack.top.user = user
    except (ImportError, AttributeError):
        pass


def _bearer_token():
    header = request.headers.get('Authorization', '')
    if header.lower().startswith('bearer '):
        return header[7:].strip()
    return None


def token_required(permission):
    """Authenticate the bearer token and check `permission` in `<group>`
    (if the route has a group). Effective permission = owner's role in the
    group AND the token's scope."""
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            user, token = WikiApiToken.authenticate(_bearer_token())
            if user is None:
                raise ApiError(401, 'Missing, invalid, expired or revoked API token.')
            _set_current_user(user)
            g.api_token = token

            group = kwargs.get('group')
            if group is not None:
                if not WikiGroup.objects(name_no_whitespace=group, active=True).first():
                    raise ApiError(404, 'No such group: {}'.format(group))
                if not user.can(group, permission):
                    raise ApiError(403, 'Your account lacks this permission in group {}.'.format(group))
                if not token.allows(permission):
                    raise ApiError(403, 'This token is read-only; create a write-scoped token to edit.')
            return f(*args, **kwargs)
        return wrapped
    return decorator


def _iso(dt):
    return dt.isoformat() if dt else None


def _page_url(group, page_id):
    return url_for('main.wiki_page', group=group, page_id=str(page_id), _external=True)


def _page_summary(group, p):
    return {
        'id': str(p.id),
        'title': p.title,
        'modified_on': _iso(p.modified_on),
        'modified_by': p.modified_by,
        'url': _page_url(group, p.id),
    }


def _page_full(group, p):
    d = _page_summary(group, p)
    d.update({
        'md': p.md or '',
        'current_version': p.current_version,
        'toc': p.toc or '',
    })
    return d


def _json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError(400, 'Request body must be a JSON object with Content-Type: application/json.')
    return data


def _get_md(data, key='md', required=True):
    md = data.get(key)
    if md is None:
        if required:
            raise ApiError(400, 'Missing "{}".'.format(key))
        return None
    if not isinstance(md, str):
        raise ApiError(400, '"{}" must be a string.'.format(key))
    if len(md) > MAX_MD_CHARS:
        raise ApiError(413, '"{}" is longer than {} characters.'.format(key, MAX_MD_CHARS))
    return md.replace('\r\n', '\n')


def _match_line_endings(md, existing):
    """Return LF-normalized `md` in the line-ending style of `existing`.

    Pages saved from the browser editor are stored with CRLF (HTML form
    submissions use CRLF). Page history stores a diff per version, so
    switching a page's line endings would record every line as changed.
    """
    if existing and '\r\n' in existing:
        return md.replace('\n', '\r\n')
    return md


def _valid_title(title):
    if not isinstance(title, str) or not title.strip():
        raise ApiError(400, 'Missing "title".')
    title = title.strip()
    if len(title) > MAX_TITLE_CHARS:
        raise ApiError(400, 'Title is longer than {} characters.'.format(MAX_TITLE_CHARS))
    if '[[' in title or ']]' in title or '\n' in title:
        raise ApiError(400, 'Title may not contain "[[", "]]" or newlines.')
    return title


def _load_page(_WikiPage, page_id, *exclude):
    if not ObjectId.is_valid(page_id):
        raise ApiError(404, 'No such page: {}'.format(page_id))
    page = _WikiPage.objects(id=page_id).exclude(*exclude).first()
    if page is None:
        raise ApiError(404, 'No such page: {}'.format(page_id))
    return page


def _snippet(md, query):
    """A short excerpt of `md` around the first query term found."""
    if not md:
        return ''
    terms = [t for t in re.findall(r'\w+', query) if len(t) > 1]
    pos = -1
    lower = md.lower()
    for t in terms:
        pos = lower.find(t.lower())
        if pos >= 0:
            break
    if pos < 0:
        pos = 0
    start = max(0, pos - SNIPPET_RADIUS)
    end = min(len(md), pos + SNIPPET_RADIUS)
    text = re.sub(r'\s+', ' ', md[start:end]).strip()
    return ('...' if start > 0 else '') + text + ('...' if end < len(md) else '')


# --------------------------------------------------------------------------
# endpoints
# --------------------------------------------------------------------------

@api.route('/me')
@token_required(Permission.READ)
def me():
    """Who the token belongs to, its scope, and the user's groups/roles."""
    user, token = g._login_user, g.api_token
    role_names = {v: k for k, v in roles.items()}
    groups = {grp: role_names.get(perm, hex(perm))
              for grp, perm in (user.permissions or {}).items()}
    return jsonify({
        'user': user.name,
        'token': {'label': token.label, 'prefix': token.prefix, 'scope': token.scope,
                  'expires_on': _iso(token.expires_on)},
        'groups': groups,
    })


@api.route('/<group>/search')
@token_required(Permission.READ)
def search(group):
    """Full-text search (title weighted 10, body 2, comments 1).

    Query params: q (required), limit (default 20, max 100), page (default 1).
    """
    q = (request.args.get('q') or '').strip()
    if not q:
        raise ApiError(400, 'Missing query parameter "q".')
    limit = max(1, min(request.args.get('limit', default=20, type=int), 100))
    page_num = max(1, request.args.get('page', default=1, type=int))

    with switch_db(WikiPage, group) as _WikiPage:
        qs = _WikiPage.objects.search_text(q).only(
            'id', 'title', 'md', 'modified_on', 'modified_by').order_by('$text_score')
        total = qs.count()
        hits = qs.skip((page_num - 1) * limit).limit(limit)
        results = []
        for p in hits:
            d = _page_summary(group, p)
            d['snippet'] = _snippet(p.md, q)
            results.append(d)
    return jsonify({'query': q, 'total': total, 'page': page_num, 'limit': limit,
                    'results': results})


@api.route('/<group>/pages', methods=['GET'])
@token_required(Permission.READ)
def list_pages(group):
    """List pages (id, title, modified). Query params:
    title (exact match), limit (default 100, max 500), page (default 1)."""
    title = request.args.get('title')
    limit = max(1, min(request.args.get('limit', default=100, type=int), 500))
    page_num = max(1, request.args.get('page', default=1, type=int))
    with switch_db(WikiPage, group) as _WikiPage:
        qs = _WikiPage.objects.only('id', 'title', 'modified_on', 'modified_by')
        if title is not None:
            qs = qs.filter(title=title.strip())
        qs = qs.order_by('-modified_on')
        total = qs.count()
        pages = [_page_summary(group, p)
                 for p in qs.skip((page_num - 1) * limit).limit(limit)]
    return jsonify({'total': total, 'page': page_num, 'limit': limit, 'pages': pages})


@api.route('/<group>/pages/<page_id>', methods=['GET'])
@token_required(Permission.READ)
def get_page(group, page_id):
    """Page markdown and metadata. `?comments=1` also returns comments."""
    with switch_db(WikiPage, group) as _WikiPage:
        page = _load_page(_WikiPage, page_id, 'html', 'refs', 'files', 'versions')
        d = _page_full(group, page)
        if request.args.get('comments') in ('1', 'true', 'yes'):
            d['comments'] = [{'id': c.id, 'author': c.author,
                              'timestamp': _iso(c.timestamp), 'md': c.md}
                             for c in (page.comments or [])]
    return jsonify(d)


@api.route('/<group>/pages', methods=['POST'])
@token_required(Permission.READ | Permission.WRITE)
def create_page(group):
    """Create a page. Body: {"title": str, "md": str, "parent_id": str?}.

    `parent_id` places the new page under that page in the sidebar tree;
    without it the page lands in the tree's unplaced pages for an admin.
    Returns 409 if the title already exists (pages that were auto-created as
    empty placeholders by a [[link]] report `"empty": true` and can be
    filled with PUT).
    """
    data = _json_body()
    title = _valid_title(data.get('title'))
    md = _get_md(data, required=False) or ''
    parent_id = data.get('parent_id')

    with switch_db(WikiPage, group) as _WikiPage, \
            switch_db(WikiCache, group) as _WikiCache:
        existing = _WikiPage.objects(title=title).only('id', 'md').first()
        if existing is not None:
            raise ApiError(409, 'A page with this title already exists.',
                           id=str(existing.id), empty=not (existing.md or '').strip(),
                           url=_page_url(group, existing.id))
        if parent_id is not None:
            _load_page(_WikiPage, parent_id, 'html', 'md', 'comments')

        page = _WikiPage(title=title, md='', html='', toc='',
                         modified_by=g._login_user.name).save()
        _cache = _WikiCache.objects.only('changes_id_title').first()
        if _cache is not None:
            _cache.add_changed_page(page.id, page.title, page.modified_on)

        # Place in the tree before saving content, so pages it links to
        # become its children.
        _add_pages_to_tree(group, parent_id, [str(page.id)])
        if md:
            save_page_content(group, page, md)
        page.reload()
        return jsonify(_page_full(group, page)), 201


@api.route('/<group>/pages/<page_id>', methods=['PUT'])
@token_required(Permission.READ | Permission.WRITE)
def replace_page(group, page_id):
    """Replace a page's markdown. Body: {"md": str, "base_version": int}.

    `base_version` must equal the page's current_version (read it with GET
    first); otherwise 409 so concurrent human edits are never overwritten.
    """
    data = _json_body()
    md = _get_md(data)
    base_version = data.get('base_version')
    if not isinstance(base_version, int):
        raise ApiError(400, 'Missing integer "base_version" (the current_version you edited).')

    with switch_db(WikiPage, group) as _WikiPage:
        page = _load_page(_WikiPage, page_id, 'html', 'comments')
        if page.current_version != base_version:
            raise ApiError(409, 'Page changed since you read it.',
                           current_version=page.current_version)
        save_page_content(group, page, _match_line_endings(md, page.md))
        page.reload()
        return jsonify(_page_full(group, page))


@api.route('/<group>/pages/<page_id>/append', methods=['POST'])
@token_required(Permission.READ | Permission.WRITE)
def append_page(group, page_id):
    """Append markdown to the end of a page (e.g. a dated log entry).
    Body: {"md": str}. No base_version needed."""
    data = _json_body()
    md = _get_md(data)
    if not md.strip():
        raise ApiError(400, '"md" is empty.')

    with switch_db(WikiPage, group) as _WikiPage:
        page = _load_page(_WikiPage, page_id, 'html', 'comments')
        current = (page.md or '').replace('\r\n', '\n').rstrip('\n')
        new_md = (current + '\n\n' + md) if current else md
        new_md = _match_line_endings(new_md, page.md)
        if len(new_md) > MAX_MD_CHARS:
            raise ApiError(413, 'Resulting page would exceed {} characters.'.format(MAX_MD_CHARS))
        save_page_content(group, page, new_md)
        page.reload()
        return jsonify(_page_full(group, page))


@api.route('/<group>/changes')
@token_required(Permission.READ)
def recent_changes(group):
    """Recently changed pages, newest first (up to 50)."""
    with switch_db(WikiPage, group) as _WikiPage, \
            switch_db(WikiCache, group) as _WikiCache:
        _cache = _WikiCache.objects.only('changes_id_title').first()
        ids = [i for i, _ in (_cache.changes_id_title if _cache else [])][::-1]
        pages = {str(p.id): p for p in _WikiPage.objects(id__in=ids).only(
            'id', 'title', 'modified_on', 'modified_by')}
        changes = [_page_summary(group, pages[str(i)]) for i in ids if str(i) in pages]
    return jsonify({'changes': changes})
