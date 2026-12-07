"""Minimal Netlify API client: a new deploy of the site where only /index.html changes.

Netlify deploys are atomic: a deploy holds the whole site, a file missing from it is
gone. So the digest carries every file of the current deploy and replaces /index.html.
"""
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.netlify.com/api/v1"
USER_AGENT = "schedgen-netlify-publish"
INDEX = "/index.html"
DEPLOY_TIMEOUT = 180
POLL_INTERVAL = 3


class NetlifyError(Exception):
    pass


def _request(method, path, token, body=None, content_type="application/json", timeout=60):
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(API + path, data=data, method=method, headers={
        "Authorization": "Bearer " + token, "User-Agent": USER_AGENT,
        "Content-Type": content_type})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise NetlifyError(
                f"Netlify не принял токен (HTTP {exc.code}). Возможно, истёк срок его действия: "
                "создайте новый и сохраните его под тем же именем.") from None
        detail = exc.read()[:300].decode("utf-8", "replace")
        raise NetlifyError(f"Netlify ответил HTTP {exc.code} на {method} {path}: {detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise NetlifyError(f"Нет связи с Netlify: {exc}") from None
    return json.loads(raw.decode("utf-8")) if raw.strip() else {}


def site_hosts(site):
    return {h for h in [site.get("custom_domain"), *(site.get("domain_aliases") or [])] if h}


def deploy_index(site_id, host, token, content, draft, title, log):
    """Deploy `content` as /index.html; returns the finished deploy (state ready).

    Returns None when the current deploy already serves exactly this file."""
    site = _request("GET", f"/sites/{site_id}", token)
    if host not in site_hosts(site):
        raise NetlifyError(f"Сайт {site_id} не обслуживает домен {host} — публикация отменена.")
    files = _request("GET", f"/sites/{site_id}/files", token)
    digest = {f["path"]: f["sha"] for f in files}
    sha = hashlib.sha1(content).hexdigest()
    if digest.get(INDEX) == sha and not draft:
        return None
    digest[INDEX] = sha
    query = "?title=" + urllib.parse.quote(title)
    deploy = _request("POST", f"/sites/{site_id}/deploys{query}", token,
                      {"files": digest, "draft": bool(draft)})
    deploy_id = deploy["id"]
    log.info("Создан деплой %s (draft=%s), файлов %d", deploy_id, draft, len(digest))
    required = set(deploy.get("required") or [])
    if required - {sha}:
        try:
            _request("POST", f"/deploys/{deploy_id}/cancel", token)
        except NetlifyError:
            pass
        raise NetlifyError("Netlify просит заново загрузить файлы, которых здесь нет: "
                           + ", ".join(sorted(required - {sha})))
    if sha in required:
        _request("PUT", f"/deploys/{deploy_id}/files/index.html", token, content,
                 content_type="application/octet-stream", timeout=120)
        log.info("index.html загружен (%d байт)", len(content))
    deadline = time.monotonic() + DEPLOY_TIMEOUT
    while True:
        deploy = _request("GET", f"/deploys/{deploy_id}", token)
        state = deploy.get("state")
        if state == "ready":
            return deploy
        if state in ("error", "rejected"):
            raise NetlifyError(f"Деплой {deploy_id} завершился ошибкой: "
                               f"{deploy.get('error_message') or state}")
        if time.monotonic() > deadline:
            raise NetlifyError(f"Деплой {deploy_id} не готов за {DEPLOY_TIMEOUT} с (состояние {state}).")
        time.sleep(POLL_INTERVAL)
