"""Jython automation script with no launch point. Open /maximo/api/script/ZZSCRIPTAPP."""

from com.ibm.json.java import JSONArray, JSONObject
from com.ibm.tivoli.maximo.util.mbo import IterableMboSet
from psdi.server import MXServer
from psdi.util import Version


def obj(**fields):
    result = JSONObject()
    result.putAll(fields)
    return result


def data():
    server = MXServer.getMXServer()
    user = request.getUserInfo()
    if request.getQueryParam("op") != "sites":
        return obj(version=Version.getProductVersion(), server=server.getName(), user=user.getUserName())

    rows = JSONArray()
    sites = server.getMboSet("SITE", user)
    try:
        sites.setOrderBy("siteid")
        for site in IterableMboSet(sites):
            rows.add(obj(site=site.getString("SITEID"), description=site.getString("DESCRIPTION")))
    finally:
        try:
            sites.cleanup()
        finally:
            sites.close()
    return obj(sites=rows)


HTML = """<!doctype html>
<html lang="en"><meta charset="utf-8"><title>Maximo system information</title>
<link rel="stylesheet" href="?resource=css">
<script src="?resource=js" defer></script>
<h1>Maximo system information</h1>
<p id="info" aria-live="polite"></p>
<button type="button" id="sites">List sites</button>
<pre id="results" aria-live="polite"></pre></html>"""

JS = r"""
async function load(op) {
  const response = await fetch('?resource=json&op=' + op);
  const data = await response.json();
  const info = op === 'info';
  const target = document.getElementById(info ? 'info' : 'results');
  target.textContent = info
    ? 'Version ' + data.version + ' | Server ' + data.server + ' | Signed in as ' + data.user
    : data.sites.map(({site, description}) => site + ' - ' + description).join('\n') || 'No sites found.';
}
document.getElementById('sites').onclick = () => load('sites');
load('info');
"""

resource = request.getQueryParam("resource")
if resource == "json":
    content_type, responseBody = "application/json", data().serialize()
else:
    css = "body{font:1rem system-ui;margin:2rem}pre{white-space:pre-wrap}"
    content_type, responseBody = {
        "css": ("text/css", css), "js": ("application/javascript", JS)
    }.get(resource, ("text/html; charset=UTF-8", HTML))
responseHeaders.put("content-type", content_type)
