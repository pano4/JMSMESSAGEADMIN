"""Maximo automation script JMSMESSAGEADMIN (Jython 2.7, no launch point).

Open /maximo/api/script/JMSMESSAGEADMIN while logged in to Maximo.
Older versions also use /maximo/oslc/script/JMSMESSAGEADMIN.
The same script serves HTML, CSS, JavaScript and the queue JSON API.
"""

from com.ibm.json.java import JSONArray, JSONObject
from java.io import ByteArrayInputStream, ByteArrayOutputStream
from java.lang import Exception as JavaException
from java.lang import Integer, Long, Number, String
from java.net import URLDecoder
from java.text import SimpleDateFormat
from java.util import Date, LinkedHashSet, Map
from java.util.regex import Pattern
from java.util.zip import GZIPInputStream, InflaterInputStream
from javax.naming import InitialContext
from jarray import zeros
from org.python.core import PyArray

from psdi.iface.jms import JMSData, JMSQueueBrowser, MaxQueueCache
from psdi.server import MXServer


UNSAFE_FILENAME_CHAR = Pattern.compile("[^A-Za-z0-9._-]")


def json_value(value):
    if isinstance(value, dict):
        obj = JSONObject()
        for key, item in value.items():
            obj.put(key, json_value(item))
        return obj
    if isinstance(value, list):
        array = JSONArray()
        for item in value:
            array.add(json_value(item))
        return array
    return value


def parse_query(query):
    params = {}
    if query is None:
        return params
    query = unicode(query).strip()
    if query.startswith(("{", "[")) or "=" not in query:
        return params
    for pair in query.split("&"):
        if pair:
            key, _, value = pair.partition("=")
            key = unicode(URLDecoder.decode(key, "UTF-8"))
            value = unicode(URLDecoder.decode(value, "UTF-8"))
            params.setdefault(key, []).append(value)
    return params


def servlet_request(api_request):
    if api_request is not None:
        try:
            return api_request.getHttpServletRequest()
        except (AttributeError, JavaException):
            pass
    return None


def read_params(api_request, http, body):
    # Servlet parameters include the form body even after the container consumes it.
    params = {}
    if http is not None:
        try:
            for entry in http.getParameterMap().entrySet():
                values = entry.getValue()
                if isinstance(values, basestring):
                    values = [values]
                if values:
                    params[unicode(entry.getKey())] = [
                        unicode(value) if value is not None else None for value in values
                    ]
        except (AttributeError, JavaException):
            pass

    if isinstance(body, PyArray):
        body = String(body, "UTF-8")
    elif isinstance(body, str):
        body = body.decode("utf-8", "replace")
    for key, values in parse_query(body).items():
        params.setdefault(key, values)

    query = {}
    if http is not None:
        try:
            query = parse_query(http.getQueryString())
        except (ValueError, JavaException):
            pass
    if not query and api_request is not None:
        for key in ("resource", "op", "queuename", "confactname", "selector", "maxcount"):
            try:
                value = api_request.getQueryParam(key)
                if value is not None:
                    query[key] = [unicode(value)]
            except (AttributeError, JavaException):
                pass
    for key, values in query.items():
        params.setdefault(key, values)
    return params


def first_param(params, key, default=""):
    values = params.get(key)
    return values[0] if values and values[0] is not None else default


def parse_config(config):
    # The queue details page displays fields from QueueConfig.toString().
    fields = {}
    description = unicode(config.toString())
    offset = description.find("queueName=")
    if offset > 0:
        description = description[offset:]
    for field in description.split("~"):
        if field.startswith("initialCtxFactory") and not field.startswith("initialCtxFactory="):
            fields["initialCtxFactory"] = field[len("initialCtxFactory"):]
        else:
            key, sep, value = field.partition("=")
            if key and sep:
                fields[key] = value
    return fields


def close_resource(resource):
    if resource is not None:
        try:
            resource.close()
        except (Exception, JavaException):
            pass


def decode_body(data):
    if data is None:
        return ""
    if len(data) > 2:
        signature = (data[0] & 0xff, data[1] & 0xff)
        stream_type = None
        if signature == (0x1f, 0x8b):
            stream_type = GZIPInputStream
        elif signature in ((0x78, 0x9c), (0x78, 0xda), (0x78, 0x01)):
            stream_type = InflaterInputStream
        if stream_type is not None:
            source = ByteArrayInputStream(data)
            stream = None
            try:
                stream = stream_type(source)
                output = ByteArrayOutputStream()
                buffer = zeros(8192, "b")
                size = stream.read(buffer)
                while size != -1:
                    output.write(buffer, 0, size)
                    size = stream.read(buffer)
                data = output.toByteArray()
            except JavaException:
                pass  # The bytes may only resemble a compressed stream.
            finally:
                close_resource(stream)
    return unicode(String(data, "UTF-8"))


def message_info(message):
    properties = message.getMessageProperties()
    props = {}
    if properties is not None:
        for name in properties.keySet():
            value = properties.get(name)
            props[unicode(name)] = unicode(value) if value is not None else None
    message_id = props.pop(JMSData.JMS_MESSAGEID, None)
    timestamp = 0
    if props.get("JMSTimestamp"):
        try:
            timestamp = Long.parseLong(props["JMSTimestamp"])
        except JavaException:
            pass
    if timestamp > 0:
        formatter = SimpleDateFormat("yyyy-MM-dd HH:mm:ss.SSS")
        props["JMSTimestamp"] = unicode(formatter.format(Date(timestamp)))
    redelivered = props.get("JMSRedelivered") or props.get(JMSData.MESSAGE_REDELIVERED)
    props["JMSRedelivered"] = (redelivered or "").lower() == "true"

    body = message.getTextMessageBody()
    if body is None:
        body = decode_body(message.getMessageBody())

    names = [props.get("SENDER"), props.get("INTERFACE")]
    names = [name for name in names if name]
    names.append(props.get("MEAMessageID") or message_id or "")
    filename = UNSAFE_FILENAME_CHAR.matcher("_".join(names)).replaceAll("_") + ".xml"
    return {"id": message_id, "ts": timestamp, "file": filename,
            "props": props, "body": unicode(body)}


def browse(queue_name, confact_name, selector, limit, count_only):
    config = MaxQueueCache.getInstance().getQueueConfig(queue_name)
    if config is None:
        raise ValueError("Queue is not configured in Maximo: " + queue_name)
    factory_name = (confact_name or "").strip()
    if factory_name in ("", "null"):
        factory_name = (config.getConfactName() or "").strip()
    if factory_name in ("", "null"):
        raise ValueError("No connection factory (confactName) for queue " + queue_name)

    env = config.getEnv()
    selector = (selector or "").strip() or None
    credentials = MXServer.getMXServer().getProperty("mxe.int.queueusercred") or ""
    browser = session = connection = context = None
    try:
        if ":" in credentials:
            # Some Maximo versions ignore credentials passed to the browser constructor.
            username, password = credentials.split(":", 1)
            context = InitialContext(env) if env else InitialContext()
            factory = context.lookup(factory_name)
            if factory is None:
                raise LookupError("JNDI lookup returned null for connection factory " + factory_name)
            connection = factory.createQueueConnection(username, password)
            session = connection.createQueueSession(False, 1)  # AUTO_ACKNOWLEDGE
            connection.start()
            browser = JMSQueueBrowser(queue_name, selector, session, env)
        else:
            browser = JMSQueueBrowser(queue_name, factory_name, selector, env, None, None)

        # Fetch one extra result to tell whether the limit truncated the list.
        limited = not count_only and 0 <= limit < Integer.MAX_VALUE
        matches = browser.getMessages(limit + 1) if limited else browser.getAllMessages()
        if matches is None:
            raise RuntimeError("Maximo JMSQueueBrowser could not read queue " + queue_name)
        total = matches.size()
        if count_only:
            return {"total": total, "messages": [], "more": False}
        more = limited and total > limit
        displayed = matches.subList(0, limit) if more else matches
        return {"total": displayed.size(), "messages": [message_info(msg) for msg in displayed],
                "more": more}
    finally:
        for resource in (browser, session, connection, context):
            close_resource(resource)


def delete_messages(queue_name, ids):
    mic = MXServer.getMXServer().lookup("MIC")
    deleted = 0
    not_found, failed = [], []
    for message_id in LinkedHashSet(ids):
        selector = "JMSMessageID = '" + message_id.replace("'", "''") + "'"
        try:
            result = mic.deleteQueueData(queue_name, selector, 1, None)
            if isinstance(result, (int, long, float, Number)) and int(result) <= 0:
                not_found.append(message_id)
            else:
                deleted += 1
        except (Exception, JavaException) as error:
            service.log_error("JMSMESSAGEADMIN: deleteQueueData failed for %s, %s: %s"
                              % (queue_name, selector, error))
            failed.append("%s (%s)" % (message_id, error))
    return {"deleted": deleted, "notFound": not_found, "failed": failed}


def queue_list():
    configs = MaxQueueCache.getInstance().getQueueConfig()
    if isinstance(configs, Map):
        configs = configs.values()
    rows = []
    for config in configs:
        fields = parse_config(config)
        name = fields.get("queueName")
        if not name:
            continue
        email = fields.get("emailaddr")
        factory = fields.get("confactName")
        rows.append({
            "queueName": name,
            "confactName": "" if factory == "null" else factory,
            "inbound": fields.get("inbound") == "true",
            "sequential": fields.get("sequential") == "true",
            "errorQueue": name.lower().endswith("err"),
            "emailaddr": "" if email in (None, "null") else email,
        })
    return sorted(rows, key=lambda row: row["queueName"].lower())


def handle_json(params, api_request, http, http_method, user_info):
    op = first_param(params, "op").strip().lower()
    if op == "queues":
        if user_info is None:
            user_info = api_request.getUserInfo()
        return {"user": unicode(user_info.getUserName()), "queues": queue_list()}

    queue_name = first_param(params, "queuename").strip()
    if not queue_name:
        raise ValueError("Parameter queuename is missing")
    config = MaxQueueCache.getInstance().getQueueConfig(queue_name)
    if config is None:
        raise ValueError("Queue is not configured in Maximo: " + queue_name)
    if op == "queue":
        return {"queue": queue_name, "config": parse_config(config)}

    factory = first_param(params, "confactname")
    selector = first_param(params, "selector")
    if op == "count":
        result = browse(queue_name, factory, selector, -1, True)
        return {"queue": queue_name, "count": result["total"]}
    if op == "messages":
        try:
            limit = Integer.parseInt(first_param(params, "maxcount", "1").strip())
        except JavaException:
            limit = 1
        result = browse(queue_name, factory, selector, limit, False)
        return {"queue": queue_name, "more": result["more"], "messages": result["messages"]}

    if op in ("delete", "deleteselector"):
        if http is not None:
            http_method = http.getMethod()
        if not http_method and api_request is not None:
            http_method = api_request.getHttpMethod()
        if unicode(http_method or "").upper() != "POST":
            raise ValueError("Delete must be sent as POST")
        if op == "deleteselector":
            selector = String(selector.strip()).trim()
            if not selector and first_param(params, "deleteall") != "true":
                raise ValueError("Deleting the entire queue requires explicit confirmation")
            if user_info is None:
                user_info = api_request.getUserInfo()
            mic = MXServer.getMXServer().lookup("MIC")
            deleted = mic.deleteQueueData(queue_name, selector or None, -1, user_info)
            service.log_info("JMSMESSAGEADMIN: user %s deleted %s message(s) from %s with selector %r"
                             % (user_info.getUserName(), deleted, queue_name, selector or None))
            return {"deleted": deleted}
        ids = [value.strip() for value in params.get("id", []) if value and value.strip()]
        if not ids:
            raise ValueError("No messages to delete")
        if user_info is None:
            user_info = api_request.getUserInfo()
        result = delete_messages(queue_name, ids)
        service.log_info("JMSMESSAGEADMIN: user %s deleted %s message(s) from %s: %s"
                         % (user_info.getUserName(), result["deleted"], queue_name, ids))
        return result
    raise ValueError("Unknown op: " + op)


PAGE_HTML = (
    '<!doctype html><html><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    '<title>JMS Message Admin</title>'
    '<link rel="stylesheet" href="?resource=css">'
    '<script src="?resource=js"></script>'
    '</head><body><noscript>This page needs JavaScript.</noscript></body></html>'
)


CSS_CODE = r'''
 body{font-family:Segoe UI,Helvetica,Arial,sans-serif;font-size:13px;margin:16px;color:#1d2733;background:#f5f7fa}
 h1{font-size:20px;margin:0 0 12px} h2{font-size:16px;margin:20px 0 8px} h2.first{margin-top:0}
 a{color:#0f62fe;text-decoration:none} a:hover{text-decoration:underline}
 /* inline-block + min-width:100%: a card fills the page width, but grows with a wide table
    (the page then scrolls horizontally instead of the table) */
 .card{display:inline-block;min-width:100%;box-sizing:border-box;background:#fff;border:1px solid #dde3ea;border-radius:6px;padding:12px 16px;margin-bottom:14px}
 table{border-collapse:collapse;width:100%;background:#fff}
 th,td{border:1px solid #dde3ea;padding:4px 8px;text-align:left;vertical-align:top}
 th{background:#eef2f7;white-space:nowrap}
 tr:hover td{background:#f8fbff}
 .scroll{border:1px solid #dde3ea}
 .kv th{width:180px}
 .props{width:auto;min-width:50%} .props th{background:#f7f9fc}
 .muted{color:#6a7785} .nowrap{white-space:nowrap} .strong{font-weight:bold} .big{font-size:16px}
 .badge{display:inline-block;padding:1px 6px;border-radius:9px;font-size:11px;background:#e5ecf6}
 .in{background:#dcf2e3} .out{background:#fde9d8} .err{background:#fbdada;color:#9b1c1c}
 .msg{padding:8px 12px;border-radius:4px;margin-bottom:12px;display:flex;gap:12px;align-items:flex-start}
 .msg span{flex:1}
 .ok{background:#dcf2e3} .bad{background:#fbdada}
 label{margin-right:16px} input[type=text]{width:420px;max-width:100%} input[type=number]{width:90px}
 button{cursor:pointer;padding:3px 10px;border:1px solid #8a99a8;border-radius:4px;background:#fff}
 button:disabled{cursor:default;opacity:.6}
 button.primary{background:#0f62fe;color:#fff;border-color:#0f62fe}
 button.danger{color:#b00020;border-color:#b00020}
 button.mini{padding:0 6px;font-size:11px}
 pre{white-space:pre-wrap;word-break:break-all;margin:0;max-height:500px;overflow:auto;background:#fbfcfe;padding:8px;border:1px solid #e3e8ee}
 .toolbar{margin:8px 0;display:flex;gap:8px;flex-wrap:wrap;align-items:center}
 /* no own scroll area: the table scrolls with the page, the header rows stay at the top of the window */
 table.ft thead{position:sticky;top:0;z-index:1}
 th.sortable{cursor:pointer;user-select:none}
 th.sortable:after{content:' \2195';color:#9aa6b2}
 th.sortable[data-dir=asc]:after{content:' \25B2';color:#1d2733}
 th.sortable[data-dir=desc]:after{content:' \25BC';color:#1d2733}
 tr.filters th{background:#f7f9fc;font-weight:normal}
 tr.filters input,tr.filters select{width:100%;box-sizing:border-box;font-size:12px;padding:2px 4px}
 /* columns that only take the width of their content (checkbox, #, actions) */
 th.shrink{width:1%} tr.filters input.num{width:3.5em}
 a.flt{border-bottom:1px dashed #0f62fe} a.flt:hover{text-decoration:none;background:#e5efff}
'''


JS_CODE = r'''
var App={user:'',queues:[],counts:{},queue:null,cf:'',selector:'',maxcount:1,queryId:0,messages:[]};
var BASE=location.pathname;
var COLS=['MEAMessageID','JMSTimestamp','INTERFACE','MSG_TRK_EXTSYS','SENDER'];
var LINK_COLS=['MEAMessageID','INTERFACE','MSG_TRK_EXTSYS','SENDER'];

/* ================= helpers ================= */
function el(id){return document.getElementById(id);}
function esc(s){
  if(s===null||s===undefined)return '';
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}
function prettyJson(source){
  JSON.parse(source);
  /* Keep the original number and string tokens, including large integers and duplicate keys. */
  var tokens=source.match(/"(?:[^"\\]|\\.)*"|\{\s*\}|\[\s*\]|[{}\[\],:]|[^\s{}\[\],:"]+/g);
  var depth=0;
  return tokens.map(function(token){
    if(token==='{'||token==='[')return token+'\n'+'  '.repeat(++depth);
    if(token==='}'||token===']')return '\n'+'  '.repeat(--depth)+token;
    if(token===',')return ',\n'+'  '.repeat(depth);
    if(token===':')return ': ';
    if(token[0]==='{'||token[0]==='[')return token[0]+token[token.length-1];
    return token;
  }).join('');
}
function indentXml(element,depth){
  if(element.getAttributeNS('http://www.w3.org/XML/1998/namespace','space')==='preserve')return;
  var children=Array.from(element.childNodes);
  if(children.some(function(child){
    return child.nodeType===4||(child.nodeType===3&&/[^\t\r\n ]/.test(child.nodeValue));
  }))return; /* Keep mixed content and CDATA together. */
  var nodes=children.filter(function(child){return child.nodeType!==3;});
  if(!nodes.length)return;
  var doc=element.ownerDocument;
  children.forEach(function(child){if(child.nodeType===3)element.removeChild(child);});
  nodes.forEach(function(child){
    element.insertBefore(doc.createTextNode('\n'+'  '.repeat(depth+1)),child);
    if(child.nodeType===1)indentXml(child,depth+1);
  });
  element.appendChild(doc.createTextNode('\n'+'  '.repeat(depth)));
}
function prettyBody(body){
  var source=body.trim();
  if(!source)return body;
  try{
    if(source[0]!=='<')return prettyJson(source);
    /* Leave documents that declare a DTD as received. */
    if(/<!DOCTYPE\b/.test(source))return body;
    var xml=new DOMParser().parseFromString(source,'application/xml');
    if(!xml.documentElement||
        xml.getElementsByTagNameNS('http://www.w3.org/1999/xhtml','parsererror').length||
        xml.getElementsByTagNameNS('http://www.mozilla.org/newlayout/xml/parsererror.xml','parsererror').length){
      return body;
    }
    indentXml(xml.documentElement,0);
    var serializer=new XMLSerializer(),declaration=source.match(/^<\?xml\s[^?]*\?>/);
    var nodes=Array.from(xml.childNodes).map(function(node){return serializer.serializeToString(node);});
    if(declaration)nodes.unshift(declaration[0]);
    return nodes.join('\n');
  }catch(error){
    return body;
  }
}
/* JSON request to this script: resource=json&op=... ; post=true sends the parameters as a form POST */
function api(op,params,post){
  var p=new URLSearchParams();
  Object.keys(params||{}).forEach(function(k){
    var v=params[k];
    if(Array.isArray(v)){v.forEach(function(x){p.append(k,x);});}
    else if(v!==undefined&&v!==null){p.append(k,v);}
  });
  var url=BASE+'?resource=json&op='+encodeURIComponent(op);
  var opt={credentials:'same-origin',headers:{'Accept':'application/json'}};
  if(post){opt.method='POST';opt.body=p;}else{var qs=p.toString();if(qs)url+='&'+qs;}
  return fetch(url,opt).then(function(r){
    return r.text().then(function(t){
      var j;
      try{j=JSON.parse(t);}catch(e){throw new Error('HTTP '+r.status+': unexpected response from the server (Maximo session expired?)');}
      if(j&&j.error)throw new Error(j.error);
      if(!r.ok)throw new Error('HTTP '+r.status);
      return j;
    });
  });
}
function notify(text,ok){
  var b=el('banner');if(!b)return;
  if(!text){b.innerHTML='';return;}
  b.innerHTML='<div class="msg '+(ok?'ok':'bad')+'"><span>'+esc(text)+'</span><button type="button" class="mini" onclick="notify()">close</button></div>';
}
function fail(e){notify(e&&e.message?e.message:String(e),false);}

/* ================= navigation (hash, so the page is never reloaded) ================= */
function queueHash(q,cf){return '#queue='+encodeURIComponent(q)+'&cf='+encodeURIComponent(cf||'');}
function route(){
  var p=new URLSearchParams(location.hash.slice(1));
  var q=p.get('queue');
  notify();
  if(q){showQueue(q,p.get('cf')||'');}else{showList();}
}
function init(){
  document.body.innerHTML='<h1>JMS Message Admin <span id="user" class="muted" style="font-size:12px;font-weight:normal"></span></h1>'+
    '<div id="banner"></div><div id="view"><div class="card muted">Loading...</div></div>';
  window.addEventListener('hashchange',route);
  api('queues').then(function(j){
    App.user=j.user;App.queues=j.queues||[];
    el('user').textContent='user: '+App.user;
    route();
  }).catch(function(e){el('view').innerHTML='';fail(e);});
}
document.addEventListener('DOMContentLoaded',init);

/* ================= client-side filter + sort (tables inside an element with data-table) =================
   Rows with class "detail" (properties, message body) belong to the data row above them. */
function tid(x){return typeof x==='string'?x:x.closest('[data-table]').getAttribute('data-table');}
function dataRows(t){var r=t.tBodies[0].rows,a=[];for(var i=0;i<r.length;i++){if(!r[i].classList.contains('detail'))a.push(r[i]);}return a;}
function detailsOf(r){var a=[],n=r.nextElementSibling;while(n&&n.classList.contains('detail')){a.push(n);n=n.nextElementSibling;}return a;}
function applyFilters(x){
  var id=tid(x),t=el(id);if(!t)return;
  var gi=el(id+'-global'),g=gi?gi.value.trim().toLowerCase():'';
  var f=t.querySelectorAll('thead tr.filters input[data-col], thead tr.filters select[data-col]');
  var rows=dataRows(t),shown=0;
  for(var i=0;i<rows.length;i++){
    var r=rows[i],d=detailsOf(r),all=r.textContent;
    for(var a=0;a<d.length;a++){
      all+=' '+(d[a].classList.contains('d-body')?(msgOf(r).body||''):d[a].textContent);
    }
    var ok=!g||all.toLowerCase().indexOf(g)>=0;
    for(var j=0;ok&&j<f.length;j++){
      var v=f[j].value.trim().toLowerCase();if(!v)continue;
      var cell=r.cells[parseInt(f[j].getAttribute('data-col'),10)];
      var txt=(cell.getAttribute('data-filter')||cell.textContent).trim().toLowerCase();
      ok=f[j].tagName==='SELECT'?txt===v:txt.indexOf(v)>=0;
    }
    r.style.display=ok?'':'none';
    for(var y=0;y<d.length;y++){d[y].style.display=ok?'':'none';}
    if(!ok){var cb=r.querySelector('input[name=msgid]');if(cb)cb.checked=false;}
    if(ok)shown++;
  }
  var c=el(id+'-count');
  if(c)c.textContent=shown+' of '+rows.length+' '+(c.getAttribute('data-noun')||'rows');
}
function clearFilters(x){
  var id=tid(x),gi=el(id+'-global');if(gi)gi.value='';
  var f=el(id).querySelectorAll('thead tr.filters input[data-col], thead tr.filters select[data-col]');
  for(var i=0;i<f.length;i++){f[i].value='';}
  applyFilters(id);
}
function sortTable(th){
  var t=th.closest('table'),c=th.cellIndex,b=t.tBodies[0];
  var asc=th.getAttribute('data-dir')!=='asc';
  var hs=t.querySelectorAll('thead th.sortable');
  for(var i=0;i<hs.length;i++){hs[i].removeAttribute('data-dir');}
  th.setAttribute('data-dir',asc?'asc':'desc');
  var rows=dataRows(t),pairs=[];
  for(var p=0;p<rows.length;p++){pairs.push([rows[p],detailsOf(rows[p])]);}
  function key(r){var x=r.cells[c];return x?(x.getAttribute('data-sort')||x.textContent).trim():'';}
  pairs.sort(function(a,z){return key(a[0]).localeCompare(key(z[0]),undefined,{numeric:true,sensitivity:'base'})*(asc?1:-1);});
  for(var k=0;k<pairs.length;k++){b.appendChild(pairs[k][0]);for(var q=0;q<pairs[k][1].length;q++){b.appendChild(pairs[k][1][q]);}}
}
function searchBox(id,placeholder,width){
  return '<input type="text" id="'+id+'-global" placeholder="'+placeholder+'" oninput="applyFilters(this)" style="width:'+width+'px">'+
    '<button type="button" onclick="clearFilters(this)">Clear filters</button>';
}
function textFilter(col,cls,ph){
  return '<th><input type="text"'+(cls?' class="'+cls+'"':'')+' data-col="'+col+'" placeholder="'+(ph||'contains...')+'" oninput="applyFilters(this)"></th>';
}
function selectFilter(col,options){
  var h='<th><select data-col="'+col+'" onchange="applyFilters(this)"><option value="">all</option>';
  options.forEach(function(o){h+='<option value="'+esc(o)+'">'+esc(o)+'</option>';});
  return h+'</select></th>';
}
function sortTh(label,cls){return '<th class="sortable'+(cls?' '+cls:'')+'" onclick="sortTable(this)">'+esc(label)+'</th>';}

/* ================= queue list ================= */
function showList(){
  App.queue=null;
  var qs=App.queues,h=[];
  h.push('<div class="card" data-table="qtable"><div class="toolbar">');
  h.push('<b id="qtable-count" data-noun="queues">'+qs.length+' of '+qs.length+' queues</b>');
  h.push(searchBox('qtable','Search all columns...',260));
  h.push('<button type="button" class="primary" onclick="countAll(this)">Count messages in all queues</button>');
  h.push('<span id="countall-info" class="muted"></span></div>');
  h.push('<div class="scroll"><table id="qtable" class="ft"><thead><tr>');
  ['Queue','Messages','Direction','Type','Error queue','Connection factory','Email'].forEach(function(x){h.push(sortTh(x));});
  h.push('</tr><tr class="filters">');
  h.push(textFilter(0));
  h.push(selectFilter(1,['has messages','empty','error']));
  h.push(selectFilter(2,['inbound','outbound']));
  h.push(selectFilter(3,['sequential','continuous']));
  h.push(selectFilter(4,['yes','no']));
  h.push(textFilter(5));
  h.push(textFilter(6));
  h.push('</tr></thead><tbody>');
  qs.forEach(function(q){
    h.push('<tr data-q="'+esc(q.queueName)+'" data-cf="'+esc(q.confactName)+'">');
    h.push('<td><a href="'+esc(queueHash(q.queueName,q.confactName))+'">'+esc(q.queueName)+'</a></td>');
    h.push('<td class="count nowrap"><span class="cnt"></span> <button type="button" class="mini" onclick="countQueue(this)">Count messages</button></td>');
    h.push('<td data-filter="'+(q.inbound?'inbound':'outbound')+'"><span class="badge '+(q.inbound?'in':'out')+'">'+(q.inbound?'inbound':'outbound')+'</span></td>');
    h.push('<td>'+(q.sequential?'sequential':'continuous')+'</td>');
    h.push('<td data-filter="'+(q.errorQueue?'yes':'no')+'">'+(q.errorQueue?'<span class="badge err">yes</span>':'no')+'</td>');
    h.push('<td>'+esc(q.confactName)+'</td><td>'+esc(q.emailaddr)+'</td></tr>');
  });
  h.push('</tbody></table></div></div>');
  el('view').innerHTML=h.join('');
  /* show counts that are already known */
  dataRows(el('qtable')).forEach(function(tr){setCount(tr.querySelector('td.count'),App.counts[tr.getAttribute('data-q')]);});
}
function setCount(td,c){
  var span=td.querySelector('.cnt');span.innerHTML='';
  if(typeof c==='number'){
    span.className='cnt '+(c>0?'strong':'muted');span.textContent=c;
    td.setAttribute('data-sort',c);td.setAttribute('data-filter',c>0?'has messages':'empty');
  }else if(c&&c.error){
    span.className='cnt';span.innerHTML='<span class="badge err" title="'+esc(c.error)+'">error</span>';
    td.setAttribute('data-sort','-1');td.setAttribute('data-filter','error');
  }else{
    span.className='cnt';td.setAttribute('data-sort','');td.setAttribute('data-filter','');
  }
}
/* counts one queue row; resolves to the number, or null on error */
function countRow(tr){
  var td=tr.querySelector('td.count'),btn=td.querySelector('button'),span=td.querySelector('.cnt'),q=tr.getAttribute('data-q');
  btn.disabled=true;span.className='cnt muted';span.textContent='...';
  return api('count',{queuename:q,confactname:tr.getAttribute('data-cf')})
    .then(function(j){App.counts[q]=j.count;return j.count;})
    .catch(function(e){App.counts[q]={error:e.message};return null;})
    .then(function(n){setCount(td,App.counts[q]);btn.disabled=false;return n;});
}
function countQueue(btn){countRow(btn.closest('tr')).then(function(){applyFilters('qtable');});}
function countAll(btn){
  var rows=dataRows(el('qtable')),i=0,done=0,total=0,errors=0,info=el('countall-info');
  btn.disabled=true;info.textContent='Counting...';
  function next(){
    if(i>=rows.length)return Promise.resolve();
    var tr=rows[i++];
    return countRow(tr).then(function(n){
      if(typeof n==='number'){total+=n;}else{errors++;}
      done++;info.textContent='Counted '+done+' of '+rows.length+' queues...';
      return next();
    });
  }
  var workers=[];for(var w=0;w<4;w++){workers.push(next());}
  Promise.all(workers).then(function(){
    btn.disabled=false;
    info.textContent=total+' messages in all queues'+(errors?' ('+errors+' could not be counted)':'');
    applyFilters('qtable');
  });
}

/* ================= queue page ================= */
function showQueue(q,cf){
  if(App.queue!==q){App.selector='';App.maxcount=1;App.messages=[];}
  App.queue=q;
  App.cf=cf;
  if(!App.cf){App.queues.forEach(function(x){if(x.queueName===q)App.cf=x.confactName;});}
  var h=[];
  h.push('<p><a href="#">&larr; All queues</a></p>');
  h.push('<div class="card"><h2 class="first">'+esc(q)+'</h2><table class="kv" id="qcfg">');
  h.push('<tr><th>Messages in queue</th><td><span id="qtotal" class="big muted">...</span> <button type="button" class="mini" onclick="refreshTotal()">Refresh</button></td></tr>');
  h.push('</table></div>');
  h.push('<div class="card"><form id="qform" onsubmit="return runQuery()"><div class="toolbar">');
  h.push('<label>Selector <input type="text" id="q-selector" value="'+esc(App.selector)+'" placeholder="e.g. INTERFACE = &#39;MXASSETInterface&#39;"></label>');
  h.push('<label>Max count <input type="number" id="q-maxcount" min="-1" value="'+App.maxcount+'"></label>');
  h.push('<button type="submit" class="primary">Query</button>');
  h.push('<button type="button" onclick="runQuery(true)">Count only</button>');
  h.push('<button type="button" class="danger" onclick="deleteBySelector(this)">Delete Messages by Selector</button>');
  h.push('</div><div class="muted">Max count -1 = all messages.</div></form></div>');
  h.push('<div id="results"></div>');
  el('view').innerHTML=h.join('');
  api('queue',{queuename:q}).then(function(j){
    var t=el('qcfg');if(!t||App.queue!==q)return;
    var rows='';
    Object.keys(j.config||{}).forEach(function(k){rows+='<tr><th>'+esc(k)+'</th><td>'+esc(j.config[k])+'</td></tr>';});
    t.insertAdjacentHTML('beforeend',rows);
  }).catch(fail);
  refreshTotal();
}
function refreshTotal(){
  var q=App.queue,s=el('qtotal');if(!s)return;
  s.className='big muted';s.textContent='...';
  api('count',{queuename:q,confactname:App.cf}).then(function(j){
    App.counts[q]=j.count;
    if(App.queue!==q||!el('qtotal'))return;
    s.className='big strong';s.textContent=j.count;
  }).catch(function(e){
    App.counts[q]={error:e.message};
    if(App.queue!==q||!el('qtotal'))return;
    s.className='';s.innerHTML='<span class="badge err">cannot count: '+esc(e.message)+'</span>';
  });
}
/* Read the form before running the requested action. */
function runQuery(countOnly){
  App.selector=el('q-selector').value;
  App.maxcount=parseInt(el('q-maxcount').value,10);
  if(isNaN(App.maxcount))App.maxcount=1;
  notify();
  doQuery(countOnly);
  return false;
}
/* With no count flag, refresh the message list after deleting. */
function doQuery(countOnly){
  var q=App.queue,r=el('results');if(!r)return Promise.resolve();
  var queryId=++App.queryId;
  r.innerHTML='<div class="card muted">Loading...</div>';
  var p={queuename:q,confactname:App.cf,selector:App.selector};
  if(!countOnly)p.maxcount=App.maxcount;
  return api(countOnly?'count':'messages',p).then(function(j){
    if(queryId!==App.queryId||el('results')!==r)return;
    if(countOnly){
      var sel=p.selector.trim();
      r.innerHTML='<div class="card"><h2 class="first">Count</h2><p class="big"><b>'+j.count+'</b> message(s) in <b>'+esc(q)+'</b>'+
        (sel?' matching <code>'+esc(sel)+'</code>':'')+'</p></div>';
    }else{
      renderMessages(j);
    }
  }).catch(function(e){
    if(queryId!==App.queryId||el('results')!==r)return;
    r.innerHTML='';
    fail(e);
  });
}

/* ================= message table ================= */
function selLiteral(v){return typeof v==='number'?String(v):"'"+String(v).split("'").join("''")+"'";}
/* cell whose value is a link: click adds "<prop> = <value>" to the Selector and runs the query */
function linkCell(prop,shown,val,cls){
  var c=cls?' class="'+cls+'"':'';
  if(shown===null||shown===undefined||shown===''||val===null||val===undefined||val===''){return '<td'+c+'>'+esc(shown)+'</td>';}
  var cond=prop+' = '+selLiteral(val);
  return '<td'+c+' data-sort="'+esc(shown)+'" data-filter="'+esc(shown)+'"><a href="#" class="flt" data-cond="'+esc(cond)+
    '" title="Query messages with '+esc(cond)+'" onclick="return filterLike(this)">'+esc(shown)+'</a></td>';
}
function filterLike(a){
  var cond=a.getAttribute('data-cond'),sel=el('q-selector'),cur=sel.value.trim();
  if(cur.indexOf(cond)<0){sel.value=cur?'('+cur+') AND '+cond:cond;}
  runQuery();
  return false;
}
function renderMessages(j){
  var msgs=j.messages||[],h=[],colspan=4+COLS.length;
  App.messages=msgs;
  h.push('<div class="card" data-table="mtable"><h2 class="first">Messages</h2>');
  h.push('<div class="muted">Showing '+msgs.length+' message(s)'+(j.more?' &ndash; more messages match, raise <i>Max count</i> to see them':'')+'.</div>');
  if(!msgs.length){el('results').innerHTML=h.join('')+'</div>';return;}
  h.push('<div class="toolbar">');
  h.push('<button type="button" onclick="downloadDisplayed()">Download displayed messages (zip)</button>');
  h.push('<button type="button" class="danger" onclick="deleteSelected()">Delete selected messages</button>');
  h.push('<button type="button" class="danger" onclick="deleteDisplayed()">Delete all displayed messages</button>');
  h.push('</div><div class="toolbar">');
  h.push('<b id="mtable-count" data-noun="messages">'+msgs.length+' of '+msgs.length+' messages</b>');
  h.push(searchBox('mtable','Search columns, properties and message content...',300));
  h.push('</div>');
  h.push('<div class="scroll"><table id="mtable" class="ft"><thead><tr>');
  h.push('<th class="shrink"><input type="checkbox" title="Select all visible" onclick="setAll(this)"></th>');
  h.push(sortTh('#','shrink')+'<th class="shrink">Actions</th>'+sortTh('JMSMessageID'));
  COLS.forEach(function(c){h.push(sortTh(c));});
  h.push('</tr><tr class="filters"><th></th>'+textFilter(1,'num','#')+'<th></th>');
  for(var k=0;k<=COLS.length;k++){h.push(textFilter(3+k));}
  h.push('</tr></thead><tbody>');
  msgs.forEach(function(m,i){
    var props=m.props||{};
    h.push('<tr data-idx="'+i+'" data-id="'+esc(m.id)+'"><td><input type="checkbox" name="msgid" value="'+esc(m.id)+'"></td>');
    h.push('<td>'+(i+1)+'</td><td class="nowrap">');
    h.push('<button type="button" data-d="body" data-l="message" onclick="toggleDetail(this)">Show message</button> ');
    h.push('<button type="button" data-d="props" data-l="properties" onclick="toggleDetail(this)">Show properties</button> ');
    h.push('<button type="button" onclick="downloadRow(this)">Download</button> ');
    h.push('<button type="button" class="danger" onclick="deleteRow(this)">Delete</button></td>');
    h.push(linkCell('JMSMessageID',m.id,m.id,'nowrap'));
    COLS.forEach(function(c){
      var v=props[c];
      if(c==='JMSTimestamp'){h.push(linkCell(c,v,m.ts>0?m.ts:null,'nowrap'));}  /* selector needs the milliseconds */
      else if(LINK_COLS.indexOf(c)>=0){h.push(linkCell(c,v,v,null));}
      else{h.push('<td>'+esc(v)+'</td>');}
    });
    h.push('</tr>');
    var pr='';
    Object.keys(props).forEach(function(k){pr+='<tr><th>'+esc(k)+'</th><td>'+esc(props[k])+'</td></tr>';});
    h.push('<tr class="detail d-props" hidden><td colspan="'+colspan+'"><table class="kv props">'+pr+'</table></td></tr>');
    h.push('<tr class="detail d-body" hidden><td colspan="'+colspan+'"><pre></pre></td></tr>');
  });
  h.push('</tbody></table></div></div>');
  el('results').innerHTML=h.join('');
}
function toggleDetail(btn){
  var tr=btn.closest('tr'),d=detailsOf(tr),kind='d-'+btn.getAttribute('data-d');
  for(var i=0;i<d.length;i++){
    if(d[i].classList.contains(kind)){
      d[i].hidden=!d[i].hidden;
      if(!d[i].hidden&&kind==='d-body'){
        var preview=d[i].querySelector('pre');
        if(!preview.dataset.formatted){
          preview.textContent=prettyBody(msgOf(tr).body||'');
          preview.dataset.formatted='true';
        }
      }
      btn.textContent=(d[i].hidden?'Show ':'Hide ')+btn.getAttribute('data-l');
    }
  }
}
function setAll(cb){
  var rows=dataRows(cb.closest('table'));
  for(var i=0;i<rows.length;i++){var c=rows[i].querySelector('input[name=msgid]');if(c)c.checked=cb.checked&&rows[i].style.display!=='none';}
}
function visibleRows(){return dataRows(el('mtable')).filter(function(r){return r.style.display!=='none';});}

/* ================= delete (POST, the page stays) ================= */
function deleteBySelector(button){
  var queue=App.queue,form=button.form,selector=el('q-selector').value.trim();
  if(!confirm('Delete all messages in queue "'+queue+'" matching this selector?\n\n'+
      (selector||'(blank)')+'\n\nThis cannot be undone.'))return;
  if(!selector&&!confirm('The selector is blank. Delete ALL messages from queue "'+queue+'"?'))return;

  button.disabled=true;
  var params={queuename:queue,selector:selector};
  if(!selector)params.deleteall='true';
  return api('deleteselector',params,true).then(function(result){
    if(el('qform')!==form)return;
    notify('Deleted '+result.deleted+' message(s) from '+queue+'.',true);
    refreshTotal();
    doQuery();
  }).catch(function(error){
    if(el('qform')===form)fail(error);
  }).finally(function(){
    button.disabled=false;
  });
}
function deleteRow(btn){doDelete([btn.closest('tr').getAttribute('data-id')],'Delete this message from the queue?');}
function deleteSelected(){
  var ids=[],c=el('mtable').querySelectorAll('input[name=msgid]:checked');
  for(var i=0;i<c.length;i++){ids.push(c[i].value);}
  if(!ids.length){alert('No messages selected.');return;}
  doDelete(ids,'Delete the '+ids.length+' selected messages from the queue?');
}
function deleteDisplayed(){
  var ids=visibleRows().map(function(r){return r.getAttribute('data-id');});
  if(!ids.length){alert('No messages displayed.');return;}
  doDelete(ids,'Delete all '+ids.length+' displayed messages from the queue?');
}
function doDelete(ids,question){
  if(!confirm(question))return;
  api('delete',{queuename:App.queue,id:ids},true).then(function(d){
    var nf=d.notFound||[],fl=d.failed||[];
    var t='Deleted '+d.deleted+' of '+ids.length+' message(s).';
    if(nf.length)t+=' Not found (already processed or deleted): '+nf.join(', ');
    if(fl.length)t+=' Failed: '+fl.join('; ');
    notify(t,!nf.length&&!fl.length);
    refreshTotal();
    doQuery();
  }).catch(fail);
}

/* ================= downloads (built in the browser from the loaded messages) ================= */
function saveBlob(blob,name){
  var a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=name;
  document.body.appendChild(a);a.click();
  setTimeout(function(){URL.revokeObjectURL(a.href);a.parentNode.removeChild(a);},1000);
}
function msgOf(tr){return App.messages[parseInt(tr.getAttribute('data-idx'),10)];}
function downloadRow(btn){
  var m=msgOf(btn.closest('tr'));
  saveBlob(new Blob([m.body||''],{type:'application/xml'}),m.file||'message.xml');
}
var CRC_T=null;
function crc32(u){
  if(!CRC_T){CRC_T=new Uint32Array(256);for(var n=0;n<256;n++){var c=n;for(var k=0;k<8;k++){c=(c&1)?(0xEDB88320^(c>>>1)):(c>>>1);}CRC_T[n]=c>>>0;}}
  var x=0xFFFFFFFF;for(var i=0;i<u.length;i++){x=CRC_T[(x^u[i])&255]^(x>>>8);}return (x^0xFFFFFFFF)>>>0;
}
/* minimal zip writer (no compression); files=[{name:'a.xml',data:Uint8Array}] */
function makeZip(files){
  var enc=new TextEncoder(),parts=[],central=[],off=0;
  function u16(v){return [v&255,(v>>>8)&255];}
  function u32(v){return [v&255,(v>>>8)&255,(v>>>16)&255,(v>>>24)&255];}
  for(var i=0;i<files.length;i++){
    var f=files[i],nm=enc.encode(f.name),crc=crc32(f.data),sz=f.data.length;
    var common=[].concat(u16(0x0800),u16(0),u16(0),u16(0x21),u32(crc),u32(sz),u32(sz),u16(nm.length),u16(0));
    var lh=new Uint8Array([0x50,0x4b,3,4].concat(u16(20),common));
    parts.push(lh,nm,f.data);
    central.push(new Uint8Array([0x50,0x4b,1,2].concat(u16(20),u16(20),common,u16(0),u16(0),u16(0),u32(0),u32(off))),nm);
    off+=lh.length+nm.length+sz;
  }
  var cs=0;for(var j=0;j<central.length;j++){cs+=central[j].length;}
  var end=new Uint8Array([0x50,0x4b,5,6].concat(u16(0),u16(0),u16(files.length),u16(files.length),u32(cs),u32(off),u16(0)));
  return new Blob(parts.concat(central,[end]),{type:'application/zip'});
}
function downloadDisplayed(){
  var rows=visibleRows(),enc=new TextEncoder(),files=[],used={};
  rows.forEach(function(tr){
    var m=msgOf(tr),base=m.file||'message.xml',name=base,n=1;
    var stem=base.slice(-4).toLowerCase()==='.xml'?base.slice(0,-4):base;
    while(used[name]){n++;name=stem+'_'+n+'.xml';}
    used[name]=true;
    files.push({name:name,data:enc.encode(m.body||'')});
  });
  if(!files.length){alert('No messages displayed.');return;}
  saveBlob(makeZip(files),App.queue.split('/').join('.').replace(/[^A-Za-z0-9._-]/g,'_')+'.zip');
}
'''

api_request = globals().get("request")
http = servlet_request(api_request)
params = read_params(api_request, http, globals().get("requestBody"))
resource = first_param(params, "resource").strip().lower()
if resource == "css":
    responseHeaders.put("content-type", "text/css")
    responseBody = CSS_CODE
elif resource == "js":
    responseHeaders.put("content-type", "application/javascript")
    responseBody = JS_CODE
elif resource == "json":
    responseHeaders.put("content-type", "application/json")
    try:
        result = handle_json(params, api_request, http,
                             globals().get("httpMethod"), globals().get("userInfo"))
    except (Exception, JavaException) as error:
        service.log_error("JMSMESSAGEADMIN: %s failed: %s" % (first_param(params, "op"), error))
        result = {"error": unicode(error)}
    responseBody = json_value(result).serialize()
else:
    responseHeaders.put("content-type", "text/html")
    responseBody = PAGE_HTML
