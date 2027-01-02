const { JSDOM } = require("jsdom"),
  assert = require("node:assert/strict");
async function test() {
  const url = "http://127.0.0.1:8080";
  const dom = new JSDOM(await (await fetch(url)).text(), {
    url,
    runScripts: "dangerously",
    beforeParse(w) {
      w.fetch = (path, options) => fetch(url + path, options);
      w.HTMLDialogElement.prototype.showModal = function () {
        this.open = true;
      };
      w.HTMLDialogElement.prototype.close = function () {
        this.open = false;
      };
    },
  });
  const w = dom.window,
    $ = (id) => w.document.getElementById(id);
  const wait = async (fn) => {
    for (let i = 0; i < 50; i++) {
      if (fn()) return;
      await new Promise((r) => setTimeout(r, 50));
    }
    throw Error("timeout " + $("error").textContent);
  };
  $("key").value = process.env.ADMIN_TOKEN;
  $("signin").requestSubmit();
  await wait(() => !$("panel").hidden);
  const ids = Array.from(w.document.querySelectorAll("[id]"), e => e.id);
  assert.equal(new Set(ids).size, ids.length);
  assert.equal($("goMonitor").getAttribute("aria-current"), "page");
  assert.equal($("authSettings").hidden,true);
  assert.equal($("totpSettings").hidden,true);
  assert.equal($("summarySite").textContent, "Semua site");
  const request = w.fetch;
  try {
    let overviewCalls = 0;
    let release;
    const delayed = new Promise(resolve => { release = resolve; });
    w.fetch = async (path, options) => {
      if (!path.startsWith("/api/dashboard?")) return request(path, options);
      const site = new URL(path,url).searchParams.get("site");
      overviewCalls++;
      if (site === "slow") await delayed;
      if (site === "failure") return new Response(null,{status:503});
      return Response.json({sites:["slow","fast","empty","failure"], hosts:site==="empty"?0:70,
        pending_hosts:site==="empty"?0:5, stale:4, services:200, states:{OK:site==="slow"?123:190, CRIT:10}, rows:[]});
    };
    $("goDashboard").click();
    await wait(() => !$("dashData").hidden);
    assert.equal($("dashRecent").textContent,"66");
    assert.equal($("dashPending").textContent,"5");
    assert.equal($("dashIssues").textContent,"10");
    assert.equal($("menuMonitor").getAttribute("aria-current"),"page");
    const switchSite = site => { $("dashSite").value = site; $("dashSite").onchange(); };
    const layoutButton = name => $("widgetEdit").querySelector('[data-layout="' + name + '"]');
    const firstCard = () => $("dashData").querySelector(".metrics").firstElementChild;
    const recent = $("dashRecent").closest("article");
    const callsBeforeEdit = overviewCalls;
    const controls = $("widgetEdit").closest("details");
    controls.open = true;
    controls.ontoggle();
    const staleCard = $("dashStale").closest("article");
    assert.equal(recent.draggable,true);
    const drag = {dataTransfer:{setData(){}},preventDefault(){}};
    recent.ondragstart(drag);
    staleCard.ondragover(drag);
    assert.ok(staleCard.classList.contains("dropTarget"));
    staleCard.ondrop(drag);
    assert.equal(firstCard(),staleCard);
    layoutButton("reset").click();
    controls.open = false;
    controls.ontoggle();
    assert.equal(recent.draggable,false);
    assert.equal(firstCard(),recent);
    controls.open = true;
    controls.ontoggle();
    layoutButton("size-0").click();
    assert.equal(w.document.activeElement,layoutButton("size-0"));
    layoutButton("right-0").click();
    assert.equal(firstCard(),$("dashStale").closest("article"));
    assert.equal(overviewCalls,callsBeforeEdit);
    switchSite("slow");
    switchSite("fast");
    await wait(() => !$("dashData").hidden);
    release();
    await new Promise(resolve => setTimeout(resolve, 20));
    assert.equal($("dashIssues").textContent,"10");
    assert.equal($("dashTrend").childElementCount,1);
    await w.loadOverview();
    assert.equal($("dashTrend").childElementCount,2);
    assert.equal(firstCard(),recent);
    assert.equal(recent.style.gridColumn,"");
    switchSite("");
    await wait(() => !$("dashData").hidden);
    assert.equal(firstCard(),$("dashStale").closest("article"));
    assert.equal(recent.style.gridColumn,"1 / -1");
    layoutButton("left-0").click();
    assert.equal(w.document.activeElement,layoutButton("size-0"));
    layoutButton("reset").click();
    assert.equal(firstCard(),recent);
    assert.equal(recent.style.gridColumn,"");
    const beforeVersions = overviewCalls;
    assert.ok($("widgetVersions").options.length >= 2);
    layoutButton("restore").click();
    assert.equal(recent.style.gridColumn,"1 / -1");
    assert.equal(w.document.activeElement,layoutButton("restore"));
    layoutButton("restore").click();
    assert.equal(recent.style.gridColumn,"");
    for (let i=0;i<12;i++) layoutButton("size-0").click();
    assert.equal($("widgetVersions").options.length,10);
    const storage = w.localStorage;
    const layoutKey = Object.keys(storage).find(k=>k.startsWith("hw.widgets.v2/") && JSON.parse(storage.getItem(k)).site==="");
    const other = JSON.parse(storage.getItem(layoutKey));
    other.revision++;
    other.order = [1,0,2,3];
    other.past = [];
    const changed = JSON.stringify(other);
    storage.setItem(layoutKey,changed);
    layoutButton("size-0").click();
    assert.equal(firstCard(),staleCard);
    assert.equal(storage.getItem(layoutKey),changed);
    assert.match($("widgetStatus").textContent,/tab lain/);
    layoutButton("reset").click();
    assert.equal(firstCard(),recent);
    assert.equal(overviewCalls,beforeVersions);
    console.log("PASS local layout restore, revision limit, stale tab and zero extra widget requests");
    const originalLayouts = w.fetch;
    try {
      const page = Array.from({length:100},(_,i)=>({owner:"ldap/test-"+i,id:i+1,revision:1}));
      w.fetch = async (path,options) => {
        if (path === "/api/layouts?site=") return Response.json(page);
        if (path === "/api/layouts?site=&after=100") return Response.json([{owner:"ldap/last",id:101,revision:2}]);
        return originalLayouts(path,options);
      };
      await $("layoutRefresh").onclick();
      assert.equal($("layoutNext").disabled,false);
      $("layoutReader").value = "token/operator";
      await $("layoutNext").onclick();
      assert.equal($("layoutList").value,"101");
      assert.equal($("layoutReader").value,"token/operator");
      assert.equal($("layoutNext").disabled,true);
      console.log("PASS layout cursor and pending reader preservation");
    } finally { w.fetch = originalLayouts; }
    await $("layoutRefresh").onclick();
    assert.equal($("layoutSave").disabled,false);
    const confirmLayout = w.confirm;
    w.confirm = () => true;
    layoutButton("right-0").click();
    $("layoutReader").value = "token/viewer";
    await $("layoutSave").onclick();
    assert.match($("layoutMessage").textContent,/Tersimpan di server/);
    const layoutId = $("layoutList").value;
    const readPath = "/api/layouts?site=&id=" + layoutId;
    const asRole = (key,body) => fetch(url + readPath, {
      headers:{"Content-Type":"application/json",Authorization:"Bearer " + key},
      method:body?"POST":"GET",body:body?JSON.stringify(body):undefined
    });
    const shared = await asRole(process.env.VIEWER_TOKEN);
    assert.equal(shared.status,200);
    assert.match(shared.headers.get("cache-control"),/no-store/);
    const [copy] = await shared.json();
    assert.equal(copy.reader,null);
    assert.equal(copy.readers,null);
    assert.equal(copy.mine,false);
    assert.equal(copy.layout.order[0],1);
    assert.equal((await asRole(process.env.OPERATOR_TOKEN)).status,404);
    assert.equal((await fetch(url+readPath)).status,401);
    $("layoutReader").value = "token/viewer\ntoken/operator\ngoogle/1234567890";
    await $("layoutSave").onclick();
    assert.match($("layoutMessage").textContent,/Tersimpan di server/);
    const multi = await (await asRole(process.env.ADMIN_TOKEN)).json();
    assert.deepEqual(multi[0].readers,["token/viewer","token/operator","google/1234567890"]);
    assert.equal((await asRole(process.env.VIEWER_TOKEN)).status,200);
    const operatorCopy = await (await asRole(process.env.OPERATOR_TOKEN)).json();
    assert.equal(operatorCopy[0].readers,null);
    assert.deepEqual(operatorCopy[0].layout,copy.layout);
    for (const readers of [["token/viewer","token/viewer"],["token/admin"],["google/has space"],
                           ["bad"],Array.from({length:9},(_,i)=>"ldap/read"+i)]) {
      await assert.rejects(w.api("layouts",{site:"",id:copy.id,revision:multi[0].revision,
        readers,...copy.layout}),/400/);
    }
    await assert.rejects(w.api("layouts",{site:"",id:copy.id,revision:multi[0].revision,
      reader:"token/viewer",readers:["token/operator"],...copy.layout}),/400/);
    $("layoutReader").value = "token/viewer";
    await $("layoutSave").onclick();
    assert.equal((await asRole(process.env.OPERATOR_TOKEN)).status,404);
    assert.equal((await asRole(process.env.VIEWER_TOKEN)).status,200);
    console.log("PASS multiple layout readers, selective revocation, hidden ACL and invalid ACL rejection");
    const overwrite = {site:"",id:copy.id,revision:1,reader:null,...copy.layout};
    assert.equal((await asRole(process.env.VIEWER_TOKEN,overwrite)).status,403);
    await assert.rejects(w.api("layouts",{...overwrite,wide:[1,1]}),/400/);
    await assert.rejects(w.api("layouts",{...overwrite,order:[1,1,2,3]}),/400/);
    await assert.rejects(w.api("layouts",{...overwrite,site:"other"}),/berubah/);
    layoutButton("reset").click();
    assert.equal(firstCard(),recent);
    await $("layoutLoad").onclick();
    assert.equal(firstCard(),staleCard);
    $("layoutReader").value = "";
    await $("layoutSave").onclick();
    assert.equal((await asRole(process.env.VIEWER_TOKEN)).status,404);
    await assert.rejects(w.api("layouts",overwrite),/berubah/);
    await assert.rejects(w.api("layouts",{...overwrite,id:null,revision:0}),/berubah/);
    layoutButton("reset").click();
    w.confirm = confirmLayout;
    assert.equal(overviewCalls,beforeVersions);
    console.log("PASS dashboard owner, reader, unrelated operator, stale revision and revoked export");
    switchSite("empty");
    await wait(() => $("dashMessage").textContent.includes("Tidak ada"));
    assert.equal($("dashData").hidden,true);
    switchSite("fast");
    await wait(() => !$("dashData").hidden);
    w.fetch = async () => new Response(null,{status:503});
    await w.loadOverview();
    assert.match($("dashMessage").textContent,/kedaluwarsa/);
    assert.equal($("dashData").hidden,false);
    switchSite("failure");
    await wait(() => $("dashMessage").textContent.includes("Gagal"));
    assert.equal($("dashData").hidden,true);
  } finally { w.fetch = request; }
  $("scope").value = "";
  $("goServices").click();
  await wait(() => Array.from($("scope").options).some(o=>o.value==="ci"));
  $("goDashboard").click();
  await wait(() => !$("dashData").hidden);
  assert.notEqual($("dashPending").textContent,"—");
  $("dashSite").value = "ci";
  $("dashSite").onchange();
  await wait(() => !$("dashData").hidden);
  $("dashViews").click();
  assert.equal($("viewSave").hidden,false);
  $("viewName").value = "CI summary";
  $("viewSave").requestSubmit();
  const entry = [...$("viewEntries").querySelectorAll("button")].find(b=>b.textContent.startsWith("CI summary"));
  assert.match(entry.textContent,/Dashboard · ci$/);
  $("modal").close();
  $("dashSite").value = "";
  $("dashSite").onchange();
  await wait(() => !$("dashData").hidden);
  $("dashViews").click();
  [...$("viewEntries").querySelectorAll("button")].find(b=>b.textContent.startsWith("CI summary")).click();
  await wait(() => !$("dashData").hidden && $("dashSite").value==="ci");
  assert.equal($("scope").value,"ci");
  assert.equal($("q").value,"");
  assert.equal($("status").value,"");
  $("dashViews").click();
  const storageKey = Object.keys(w.localStorage).find(k=>k.startsWith("rustmon.views.v1/") &&
    w.localStorage.getItem(k).includes("CI summary"));
  const before = JSON.parse(w.localStorage.getItem(storageKey));
  const saved = before.find(v=>v.name==="CI summary");
  assert.equal(saved.dashboard,true);
  const external = JSON.stringify([...before,{...saved,name:"Second tab"}]);
  w.localStorage.setItem(storageKey,external);
  const dropView = name => [...$("viewEntries").children].find(row=>row.textContent.startsWith(name)).lastElementChild.click();
  dropView("CI summary");
  assert.match($("hostError").textContent,/tab lain/);
  assert.equal(w.localStorage.getItem(storageKey),external);
  dropView("Second tab");
  dropView("CI summary");
  $("modal").close();
  $("dashSite").value = "";
  $("dashSite").onchange();
  await wait(() => !$("dashData").hidden);
  console.log("PASS dashboard saved site, clean service filters and stale-tab delete protection");
  $("dashStates").querySelectorAll("button")[1].click();
  assert.equal($("status").value,"CRIT");
  $("status").value = "";
  await w.refresh();
  $("goHosts").click();
  assert.equal($("goHosts").getAttribute("aria-current"),"page");
  assert.equal($("crumbRoot").textContent,"Monitor");
  assert.equal($("viewTitle").textContent,"All Hosts");
  assert.equal($("workers").hidden,true);
  $("goServices").click();
  await wait(() => !$("pageCsv").disabled);
  console.log("PASS dashboard aggregates, late site response, stale data, state drilldown and Hosts shortcut");
  const initial = $("summary").hidden;
  $("toggleSummary").click();
  assert.equal($("summary").hidden, !initial);
  assert.equal($("toggleSummary").getAttribute("aria-expanded"), String(initial));
  $("toggleSummary").click();
  $("contrast").click();
  assert.ok(w.document.body.classList.contains("contrast"));
  $("contrast").click();
  $("menuSetup").click();
  assert.match($("destinations").textContent, /Tambah host/);
  $("menuClose").click();
  $("menuCustomize").click();
  Array.from($("destinations").querySelectorAll("button"))
    .find(b => b.textContent.includes("ringkasan site")).click();
  assert.equal($("summary").hidden, !initial);
  $("toggleSummary").click();
  $("menuMonitor").click();
  $("menuFilter").value = "NOC";
  $("menuFilter").dispatchEvent(new w.Event("input"));
  assert.equal($("destinations").querySelectorAll("button").length, 1);
  $("menuClose").click();
  $("scope").value = "ci";
  $("goNoc").click();
  await wait(() => $("noc").getAttribute("aria-pressed") === "true");
  assert.equal($("crumbPage").textContent, "NOC · Host");
  assert.equal($("nocHealth").hidden, false);
  assert.match($("nocHealth").textContent, /INFRA .*ENDPOINT/);
  $("light").click();
  assert.ok(w.document.body.classList.contains("light"));
  $("contrast").click();
  assert.equal($("light").getAttribute("aria-pressed"), "false");
  assert.ok(!w.document.body.classList.contains("light"));
  $("contrast").click();
  assert.equal($("enterWall").hidden, false);
  console.log("PASS NOC health banner and independent theme options");
  $("enterWall").click();
  assert.ok(w.document.body.classList.contains("wallboard"));
  assert.equal(w.document.activeElement, $("leaveWall"));
  assert.match($("wallScope").textContent, /^ci · /);
  assert.equal($("wallTime").textContent, $("stamp").textContent);
  await w.refresh();
  assert.equal($("wallBar").hidden, false);
  w.document.dispatchEvent(new w.KeyboardEvent("keydown", {key:"Escape"}));
  assert.equal($("wallBar").hidden, true);
  assert.equal(w.document.activeElement, $("enterWall"));
  assert.equal($("scope").value, "ci");
  $("enterWall").click();
  $("leaveWall").click();
  assert.ok(!w.document.body.classList.contains("wallboard"));
  console.log("PASS DOM NOC wallboard refresh, scope and keyboard exit");
  assert.equal($("summarySite").textContent, "ci");
  assert.ok($("serviceTable").hidden);
  assert.ok($("cards").children.length > 0);
  const alarmCard = w.document.createElement("div");
  alarmCard.innerHTML = w.hostCard({site:"lab",host:"PC-01",id:1,service:"Memory",state:"OK",
    hardware_critical:true,stale:false,hardware_source:{id:8,state:"CRIT",service:"Health_Battery <b>",
      historical:true,ts:"2026-12-17T02:00:00Z"}});
  const alarmLink = alarmCard.querySelector('[data-alarm="CRIT"]');
  assert.equal(alarmLink.dataset.i,"8");
  assert.match(alarmLink.textContent,/Health_Battery <b>/);
  assert.match(alarmLink.textContent,/Histori 24 jam/);
  assert.equal(alarmLink.querySelector("b b"),null);
  assert.equal(alarmCard.querySelector("button").dataset.i,"1");
  console.log("PASS hardware alarm target, escaped name and historical timestamp label");
  let alarmBlob;
  const priorCreate = w.URL.createObjectURL, priorRevoke = w.URL.revokeObjectURL;
  const priorClick = w.HTMLAnchorElement.prototype.click;
  w.URL.createObjectURL = blob => { alarmBlob = blob; return "blob:alarm"; };
  w.URL.revokeObjectURL = () => {};
  w.HTMLAnchorElement.prototype.click = function() { assert.equal(this.download,"hwmonitoring-noc-1.csv"); };
  w.exportDashboardPage([
    {service:"Memory",state:"OK",hardware_source:{service:"=Test",state:"CRIT",ts:"2026-12-17T02:00:00Z",historical:true}},
    {hardware_source:{service:"Storage_Health_Test",state:"WARN",historical:false}},
    {hardware_source:null}
  ],true,"hwmonitoring-noc-1.csv");
  w.HTMLAnchorElement.prototype.click = priorClick;
  w.URL.createObjectURL = priorCreate;
  if (priorRevoke) w.URL.revokeObjectURL = priorRevoke;
  const alarmLines = (await new Promise((resolve,reject) => {
    const reader = new w.FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsText(alarmBlob);
  })).split("\r\n");
  assert.match(alarmLines[0], /alarm_service,alarm_state,alarm_sample,alarm_historical$/);
  assert.match(alarmLines[1], /"Memory","OK".*"'=Test","CRIT","2026-12-17T02:00:00Z","true"$/);
  assert.match(alarmLines[2], /"Storage_Health_Test","WARN","","false"$/);
  assert.match(alarmLines[3], /"","","",""$/);
  console.log("PASS NOC CSV focus, protected formula, historical, current and absent alarm");
  const openBook = $("cards").querySelector("[data-book]");
  assert.ok(openBook);
  const bookUrl = url + "/api/hosts/" + openBook.dataset.book + "/contacts";
  const contactsAs = (key,save=false) => fetch(bookUrl,{
    method:save?"POST":"GET",headers:{Authorization:"Bearer "+key,"Content-Type":"application/json"},
    body:save?JSON.stringify({revision:0,contacts:{}}):undefined
  });
  assert.equal((await contactsAs(process.env.VIEWER_TOKEN)).status,403);
  assert.equal((await contactsAs(process.env.OPERATOR_TOKEN,true)).status,403);
  const operatorBook = await contactsAs(process.env.OPERATOR_TOKEN);
  assert.equal(operatorBook.status,200);
  assert.match(operatorBook.headers.get("cache-control"),/no-store/);
  await operatorBook.json();
  openBook.click();
  await wait(()=>$("backBook"));
  assert.equal($("book").querySelectorAll("fieldset").length,3);
  const bookFetch = w.fetch;
  try {
    w.fetch = async (path,options) => options?.method==="POST" && path.endsWith("/contacts")
      ? new Response(null,{status:409}) : bookFetch(path,options);
    $("book").querySelector('[name="pic_name"]').value = "Local fixture";
    $("book").querySelector("form").requestSubmit();
    await wait(()=>!$("reloadBook").hidden);
    assert.match($("hostError").textContent,/editor lain/);
    assert.equal($("book").querySelector('[name="pic_name"]').value,"Local fixture");
    assert.equal($("book").querySelector('[type="submit"]').disabled,true);
  } finally { w.fetch = bookFetch; }
  $("backBook").click();
  assert.equal($("modal").open,false);
  assert.equal(w.document.activeElement.dataset.book,openBook.dataset.book);
  console.log("PASS NOC Cardbook role checks, no-store, conflict and focus return");
  $("cards").querySelector("button").click();
  await wait(() => $("modal").open);
  $("modal").close();
  $("noc").click();
  await wait(() => !$("serviceTable").hidden);
  $("problems").click();
  await wait(() => $("problems").getAttribute("aria-pressed") === "true");
  assert.equal($("status").value, "PROBLEM");
  assert.ok($("rows").children.length > 0);
  for (const badge of $("rows").querySelectorAll(".badge")) assert.notEqual(badge.textContent, "OK");
  $("status").value = "WARN";
  $("status").onchange();
  await wait(() => $("problems").getAttribute("aria-pressed") === "false" && $("rows").children.length === 1);
  const exportRow = $("rows").querySelector("[data-export]");
  const exportId = exportRow.closest("tr").dataset.i;
  exportRow.click();
  await wait(() => $("modal").open);
  assert.equal(w.document.activeElement, $("xlsxDays"));
  assert.ok($("content").textContent.includes("Memory"));
  const windows = ["s300","s900","s1800","s3600","s18000","s43200","1","7",
    "30","90","180","365","730","1460","1825"];
  assert.deepEqual(Array.from($("xlsxDays").options, option => option.value), windows);
  assert.equal($("period").value, "");
  assert.equal($("xlsxDays").value, "1");
  for (const value of windows) {
    $("period").value = value;
    await $("period").onchange();
    assert.equal($("xlsxDays").value, value);
    assert.equal($("scheduled").disabled, !["1","30","365","1825"].includes(value));
    assert.ok($("trendPanel").querySelector("circle"), value);
  }
  for (const query of ["seconds=301", "days=1&seconds=300", "days=2147483647"]) {
    const res = await fetch(url + "/api/checks/" + exportId + "/series?" + query,
      {headers: {Authorization:"Bearer " + process.env.ADMIN_TOKEN}});
    assert.equal(res.status, 400);
  }
  console.log("PASS contextual export, 15 graph windows and rejected ambiguous periods");
  $("period").value = "s300";
  $("comparePeriod").checked = true;
  await $("comparePeriod").onchange();
  assert.equal($("periodStats").tBodies[0].rows.length,2);
  assert.equal($("trendPanel").querySelectorAll("[data-window]").length,2);
  assert.equal($("periodStats").tBodies[0].rows[1].cells[4].textContent,"—");
  $("trendPanel").querySelector('[data-zoom="2"]').click();
  assert.equal($("trendPanel").querySelector('[data-zoom="2"]').getAttribute("aria-pressed"),"true");
  $("period").value = "";
  await $("period").onchange();
  assert.equal($("comparePeriod").disabled,true);
  assert.equal($("comparePeriod").checked,false);
  assert.equal($("periodStats"),null);
  console.log("PASS previous period overlay, empty baseline, synchronized zoom and reset");
  const gap = w.chart([1,null,3].map((value,i) => ({
    ts: new Date(i*300000).toISOString(), value
  })), "%", 300);
  const sample = w.document.createElement("div");
  sample.innerHTML = gap;
  assert.equal(sample.querySelectorAll("circle").length, 2);
  assert.equal(sample.querySelector(".trend").getAttribute("d").split("M").length, 3);
  $("period").value = "30";
  await $("period").onchange();
  assert.equal($("xlsxDays").value, "30");
  assert.match($("trendPanel").textContent, /Rata-rata per 60 menit/);
  assert.ok($("trendPanel").querySelector("circle"));
  $("period").value = "";
  await $("period").onchange();
  assert.match($("trendPanel").textContent, /120 sampel/);
  console.log("PASS series endpoint, missing data and XLSX time selection");
  assert.match($("sla").textContent, /Ketersediaan terukur/);
  assert.equal($("sla").querySelector("meter").max, 100);
  assert.equal($("sla").querySelectorAll(".hourTable tbody tr").length, 24);
  assert.equal($("sla").querySelector("details").open, false);
  assert.equal($("slaHours").children.length,24);
  $("slaHours").children[0].click();
  assert.equal($("sla").querySelector("details").open,true);
  assert.ok($("sla").querySelector(".hourTable tbody tr:last-child").style.backgroundColor);
  $("slaHours").children[23].click();
  assert.equal($("slaHours").children[0].getAttribute("aria-pressed"),"false");
  assert.ok($("sla").querySelector(".hourTable tbody tr:first-child").style.backgroundColor);
  $("sla").querySelector("details").open = false;
  console.log("PASS 24 hourly availability bars, maintenance and reverse table navigation");
  assert.match($("slaMaintenance").textContent,/SLA utama tetap mencakup maintenance/);
  assert.equal($("sla").querySelectorAll(".hourTable tbody tr:first-child td").length,9);
  assert.match(w.slaReport({maintenance_seconds:3600,maintenance_down_seconds:0,
    outside_measured_seconds:0,outside_availability_pct:null,up_seconds:0,down_seconds:0,
    unknown_seconds:86400,coverage_pct:0,availability_pct:null,end:new Date().toISOString()}),
    /Di luar maintenance · Belum ada data/);
  const track = $("slaTrack"), intervals = $("slaIntervals");
  assert.ok(track.children.length > 0 && track.children.length <= 256);
  assert.equal(intervals.querySelectorAll("tbody tr").length,track.children.length);
  track.lastElementChild.click();
  assert.ok(intervals.closest("details").open);
  assert.equal(intervals.querySelector("tbody tr:last-child").getAttribute("aria-current"),"true");
  track.firstElementChild.focus();
  assert.equal(intervals.querySelector("tbody tr:first-child").getAttribute("aria-current"),"true");
  assert.equal(track.firstElementChild.getAttribute("aria-pressed"),"true");
  const span = {state:"GAP",seconds:3600,start:0,end:3600000};
  assert.match(w.slaTimeline({timeline:[span],timeline_truncated:true},"UTC"),/Hanya 256 interval/);
  assert.equal(w.slaTimeline({timeline:[{...span,state:"<img>"}]},"UTC"),"");
  console.log("PASS chronological SLA strip and keyboard drilldown");
  const zones = [...$("officeHours").querySelectorAll("tbody tr")];
  assert.deepEqual(zones.map(r=>r.cells[0].textContent),["WIB","WITA","WIT"]);
  assert.ok(zones.every(r=>r.cells.length===9 && !r.textContent.includes("NaN")));
  const emptyPeriod = {window_seconds:0,up_seconds:0,down_seconds:0,unknown_state_seconds:0,
    gap_seconds:0,maintenance_seconds:0,measured_seconds:0,availability_pct:null};
  const example = w.slaReport({...emptyPeriod,end:0,coverage_pct:0,
    office_schedule:{label:"Hari ISO 1–7 07:30–16:00",source:"/lab"},office_hours:{
    WIB:emptyPeriod,WITA:{...emptyPeriod,window_seconds:30,gap_seconds:30},
    WIT:{...emptyPeriod,window_seconds:30,up_seconds:30,measured_seconds:30,availability_pct:100}}});
  assert.match(example,/Di luar jadwal.*Belum ada data.*100\.000%/s);
  assert.match(example,/Jam layanan · Hari ISO 1–7 07:30–16:00/);
  assert.match(example,/Sumber kalender: \/lab/);
  console.log("PASS service calendars distinguish off-hours, uncovered and measured time");
  console.log("PASS DOM hourly SLA table");
  assert.match(w.slaReport({availability_pct:null, coverage_pct:0, unknown_seconds:86400,
    up_seconds:0, down_seconds:0, end:0}), /Belum ada data/);
  const beforeScan = [{id:1,name:"<cpu>",state:"OK",lifecycle:"active"}];
  assert.match(w.discoveryDiff(beforeScan,beforeScan), /status \(0\)/);
  assert.match(w.discoveryDiff(beforeScan,[{...beforeScan[0],lifecycle:"vanished"}]), /&lt;cpu&gt;.*vanished/);
  w.trend([1,2,3,4].map((value,i) => ({ts:new Date(i*60000).toISOString(),value})), "%");
  $("trendPanel").querySelector('[data-zoom="2"]').click();
  assert.equal($("trendPanel").querySelectorAll("circle").length,2);
  $("widgetEdit").querySelector("button").click();
  assert.equal($("dashRecent").closest("article").style.gridColumn,"1 / -1");
  $("widgetEdit").lastElementChild.click();
  assert.equal($("dashRecent").closest("article").style.gridColumn,"");
  const checkPath = "checks/" + exportId;
  const baseRule = (await w.api(checkPath)).check;
  const item = {id:Number(exportId),rule:{unit:baseRule.unit,revision:baseRule.rule_revision,warn:70,crit:90}};
  await assert.rejects(w.api(checkPath + "/rule",{changes:[item,item]}),/400/);
  await assert.rejects(w.api(checkPath + "/rule",{changes:[item,{...item,id:9007199254740991}]}),/berubah/);
  assert.equal((await w.api(checkPath)).check.rule_revision,baseRule.rule_revision);
  assert.equal($("changeCount").hidden,true);
  $("warn").value = "70";
  $("crit").value = "90";
  $("stageRule").click();
  assert.equal($("changeCount").textContent,"1");
  assert.equal($("changeCount").hidden,false);
  $("modal").close();
  $("menuChanges").click();
  assert.match($("ruleQueue").textContent,/70 \/ 90/);
  assert.equal($("activateRules").disabled,true);
  await $("previewRules").onclick({currentTarget:$("previewRules")});
  assert.equal($("activateRules").disabled,false);
  $("ruleQueue").querySelector("[data-drop]").click();
  assert.equal($("changeCount").hidden,true);
  assert.equal($("activateRules").hidden,true);
  assert.equal((await w.api(checkPath)).check.rule_revision,baseRule.rule_revision);
  $("modal").close();
  await w.detail(exportId);
  console.log("PASS Changes menu, shared draft count, simulation and cancellation");
  const oldForm = $("rule");
  $("warn").value = "70";
  $("crit").value = "90";
  $("stageRule").click();
  assert.equal($("activateRules").hidden,false);
  await $("previewRules").onclick({currentTarget:$("previewRules")});
  assert.equal($("ruleImpact").querySelectorAll("tbody tr").length,1);
  assert.equal((await w.api(checkPath)).check.rule_revision,baseRule.rule_revision);
  $("ruleQueue").querySelector("button").click();
  assert.equal($("ruleImpact").textContent,"");
  assert.equal($("previewRules").hidden,true);
  assert.equal($("activateRules").hidden,true);
  $("stageRule").click();
  assert.equal($("activateRules").disabled,true);
  await $("previewRules").onclick({currentTarget:$("previewRules")});
  assert.equal($("activateRules").disabled,false);
  $("stageAgent").click();
  assert.equal($("activateRules").disabled,true);
  assert.equal($("ruleImpact").textContent,"");
  await $("previewRules").onclick({currentTarget:$("previewRules")});
  assert.match($("ruleImpact").textContent,/Menunggu agen/);
  $("stageRule").click();
  assert.equal($("activateRules").disabled,true);
  await $("previewRules").onclick({currentTarget:$("previewRules")});
  const priorApproval = w.confirm;
  w.confirm = () => false;
  $("activateRules").click();
  assert.equal((await w.api(checkPath)).check.rule_revision,baseRule.rule_revision);
  w.confirm = () => true;
  $("activateRules").click();
  w.confirm = priorApproval;
  console.log("PASS staged agent reset, simulation invalidation and cancelled activation");
  await wait(() => $("rule") && $("rule") !== oldForm && $("crit").value === "90");
  await assert.rejects(w.api(checkPath + "/rule",{changes:[item]}),/berubah/);
  assert.match($("effectiveRule").querySelector("tbody tr").textContent,/70 \/ 90.*✓ Berlaku/);
  const custom = $("rule");
  await $("ruleHistory").onclick({currentTarget:$("ruleHistory")});
  const restoreRule = $("ruleVersions").querySelector("button");
  assert.ok(restoreRule);
  assert.match($("ruleVersions").textContent,/70 \/ 90/);
  const originalConfirm = w.confirm;
  w.confirm = () => false;
  await restoreRule.onclick();
  assert.equal($("rule"),custom);
  w.confirm = () => true;
  await restoreRule.onclick();
  w.confirm = originalConfirm;
  await wait(() => $("rule") && $("rule") !== custom && $("warn").value === "");
  assert.match($("effectiveRule").querySelector("tbody tr:last-child").textContent,/Agen.*✓ Berlaku/);
  const history = await w.api(checkPath + "/rule");
  assert.equal(history[0].restored_from,history[1].activation);
  assert.equal(history[1].available,false);
  const forbidden = await fetch(url + "/api/" + checkPath + "/rule", {
    headers:{Authorization:"Bearer " + process.env.VIEWER_TOKEN}
  });
  assert.equal(forbidden.status,403);
  const revertedForm = $("rule");
  $("warn").value = "70";
  $("crit").value = "90";
  $("rule").requestSubmit();
  await wait(() => $("rule") && $("rule") !== revertedForm && $("crit").value === "90");
  const reapplied = $("rule");
  $("resetRule").click();
  await wait(() => $("rule") && $("rule") !== reapplied && $("warn").value === "");
  $("note").value = "test ack";
  $("ack").requestSubmit();
  await wait(() => $("rows").textContent.includes("✓ ACK"));
  $("rows").querySelector("button").click();
  await wait(() => $("modal").open);
  $("undo").click();
  await wait(() => !$("rows").textContent.includes("✓ ACK"));
  console.log("PASS DOM login, site and status filters, detail, ACK and undo");
  $("inbox").click();
  const unread = () => $("content").querySelector("[data-read]");
  await wait(() => $("modal").open && unread());
  const first = unread();
  first.click();
  await wait(() => !first.isConnected);
  $("modal").close();
  console.log("PASS DOM rule override, reset and mark notification read");
  $("reportsButton").click();
  await wait(()=>$("modal").open && $("reportTable"));
  assert.ok($("reportTable").textContent.includes("ci / "));
  assert.ok($("reportPrev").disabled);
  let csv;
  w.URL.createObjectURL = blob => { csv=blob; return "blob:report"; };
  w.URL.revokeObjectURL = () => {};
  w.HTMLAnchorElement.prototype.click = function() {
    assert.equal(this.download, "hwmonitoring-inventory.csv");
  };
  assert.ok($("exportPage"));
  $("exportCsv").click();
  await wait(()=>csv);
  const content=await new Promise((resolve,reject)=>{
    const reader=new w.FileReader();
    reader.onload=()=>resolve(reader.result);
    reader.onerror=reject;
    reader.readAsText(csv);
  });
  assert.match(content,/site,host,alias/);
  assert.match(content,/"ci","test-/);
  const serviceBook = url + "/api/reports/xlsx?site=ci&scope=live_services";
  assert.equal((await fetch(serviceBook)).status,401);
  const viewerBook = await fetch(serviceBook, {
    headers:{Authorization:"Bearer " + process.env.VIEWER_TOKEN}
  });
  assert.equal(viewerBook.status,200);
  assert.match(viewerBook.headers.get("content-type"), /spreadsheetml/);
  await viewerBook.arrayBuffer();
  $("bookSite").value = "ci";
  $("bookSite").onchange();
  assert.ok($("bookChoices").options.length);
  $("bookHost").value = $("bookChoices").options[0].value;
  $("bookScope").value = "alerts";
  $("bookScope").onchange();
  assert.match($("bookHint").textContent,/ACK/);
  let filename;
  const oldClick = w.HTMLAnchorElement.prototype.click;
  w.HTMLAnchorElement.prototype.click = function() { filename = this.download; };
  await $("scopeBook").onsubmit({preventDefault(){}});
  assert.equal(filename,"hwmonitoring-alerts.xlsx");
  assert.ok(csv.size > 0);
  assert.equal($("bookDates").hidden,false);
  const day = offset => new Date(Date.now() + offset * 86400000).toISOString().slice(0,10);
  $("bookFrom").value = day(-1);
  filename = "";
  await $("scopeBook").onsubmit({preventDefault(){}});
  assert.equal(filename,"");
  assert.match($("hostError").textContent,/kedua tanggal/);
  $("bookThrough").value = day(1);
  const previousFetch = w.fetch;
  let observedDates;
  w.fetch = (input, ...args) => {
    const endpoint = new URL(input,url);
    if (endpoint.pathname === "/api/reports/xlsx")
      observedDates = [endpoint.searchParams.get("from"),endpoint.searchParams.get("through")];
    return previousFetch(input,...args);
  };
  try {
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(filename,"hwmonitoring-alerts.xlsx");
    assert.deepEqual(observedDates,[day(-1),day(1)]);
    $("bookScope").value = "host_sla";
    await $("bookScope").onchange();
    assert.equal($("bookDates").hidden,false);
    assert.equal($("bookFrom").value,"");
    assert.equal($("bookThrough").value,"");
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.deepEqual(observedDates,[null,null]);
  } finally {
    w.fetch = previousFetch;
    $("bookFrom").value = "";
    $("bookThrough").value = "";
  }
  console.log("PASS event export date selection, paired validation and scope isolation");
  $("bookScope").value = "host_sla";
  await $("bookScope").onchange();
  assert.match($("bookHint").textContent,/UNREACHABLE/);
  assert.equal($("metricRangeBox").hidden,false);
  assert.equal($("metricRange").querySelector('option[value="7d"]').disabled,true);
  $("metricRange").value = "5m";
  const slaFetch = w.fetch;
  let slaPreset, slaParams;
  w.fetch = (input, ...args) => {
    const endpoint = new URL(input,url);
    if (endpoint.pathname === "/api/reports/xlsx") {
      slaParams = endpoint.searchParams;
      slaPreset = slaParams.get("range");
    }
    return slaFetch(input,...args);
  };
  try {
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(slaPreset,"5m");
    $("bookFrom").value = day(-1);
    $("bookThrough").value = day(0);
    $("bookFrom").oninput();
    assert.equal($("metricRange").disabled,true);
    filename = "";
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(filename,"");
    assert.match($("hostError").textContent,/hari UTC yang sudah selesai/);
    $("bookThrough").value = day(-1);
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(filename,"hwmonitoring-host_sla.xlsx");
    assert.equal(slaParams.get("from"),day(-1));
    assert.equal(slaParams.get("through"),day(-1));
    assert.equal(slaParams.has("range"),false);
  } finally {
    w.fetch = slaFetch;
    $("metricRange").value = "24h";
  }
  assert.equal(filename,"hwmonitoring-host_sla.xlsx");
  const historyBook = serviceBook.replace("live_services","host_sla");
  const historyViewer = await fetch(historyBook, {
    headers:{Authorization:"Bearer " + process.env.VIEWER_TOKEN}
  });
  assert.equal(historyViewer.status,200);
  await historyViewer.arrayBuffer();
  for (const role of ["VIEWER_TOKEN","OPERATOR_TOKEN"]) {
    const deniedObservation = await fetch(url + "/api/hosts/1/observations", {
      method:"POST", headers:{Authorization:"Bearer " + process.env[role],"Content-Type":"application/json"},
      body:JSON.stringify({state:"UNKNOWN",revision:1})
    });
    assert.equal(deniedObservation.status,403);
  }
  console.log("PASS host SLA download and role boundaries for observation writes");
  $("bookScope").value = "service_sla";
  await $("bookScope").onchange();
  assert.equal($("bookDates").hidden,false);
  assert.equal($("bookFrom").value,"");
  assert.equal($("bookThrough").value,"");
  assert.equal($("metricRange").disabled,false);
  $("bookFrom").value = day(-1);
  $("bookThrough").value = day(-1);
  $("bookFrom").oninput();
  await $("scopeBook").onsubmit({preventDefault(){}});
  assert.equal(filename,"hwmonitoring-service_sla.xlsx");
  $("bookScope").value = "rrd_matrix";
  await $("bookScope").onchange();
  assert.equal($("matrixBox").hidden,false);
  assert.equal($("bookHost").required,true);
  const metrics = Array.from($("matrixChoices").querySelectorAll('input[data-unit="%"]'));
  assert.ok(metrics.length >= 2);
  filename = "";
  await $("scopeBook").onsubmit({preventDefault(){}});
  assert.match($("hostError").textContent,/1–8 layanan/);
  assert.equal(filename,"");
  metrics[0].checked = true;
  await $("scopeBook").onsubmit({preventDefault(){}});
  assert.equal($("hostError").textContent,"");
  assert.equal(filename,"hwmonitoring-rrd_matrix.xlsx");
  metrics[1].checked = true;
  await $("scopeBook").onsubmit({preventDefault(){}});
  assert.equal(filename,"hwmonitoring-rrd_matrix.xlsx");
  assert.equal($("metricRangeBox").hidden,false);
  const matrixFetch = w.fetch;
  let matrixPreset, matrixParams;
  w.fetch = (input, ...args) => {
    const endpoint = new URL(input,url);
    if (endpoint.pathname === "/api/reports/xlsx") {
      matrixParams = endpoint.searchParams;
      matrixPreset = matrixParams.get("range");
    }
    return matrixFetch(input,...args);
  };
  try {
    $("metricRange").value = "5m";
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(matrixPreset,"5m");
    assert.equal($("hostError").textContent,"");
    assert.equal($("bookDates").hidden,false);
    $("bookFrom").value = day(-1);
    $("bookThrough").value = day(0);
    $("bookFrom").oninput();
    assert.equal($("metricRange").disabled,true);
    filename = "";
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.match($("hostError").textContent,/hari UTC yang sudah selesai/);
    assert.equal(filename,"");
    $("bookThrough").value = day(-1);
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(filename,"hwmonitoring-rrd_matrix.xlsx");
    assert.equal(matrixParams.get("from"),day(-1));
    assert.equal(matrixParams.get("through"),day(-1));
    assert.equal(matrixParams.has("range"),false);
    assert.equal($("metricRange").disabled,true);
  } finally {
    w.fetch = matrixFetch;
    $("metricRange").value = "24h";
  }
  $("bookScope").value = "full";
  await $("bookScope").onchange();
  assert.equal($("bookDates").hidden,true);
  assert.equal($("bookFrom").value,"");
  assert.equal($("bookThrough").value,"");
  assert.equal($("bookHost").required,true);
  assert.match($("matrixLegend").textContent,/opsional/);
  assert.equal($("matrixChoices").querySelectorAll("input:checked").length,0);
  await $("scopeBook").onsubmit({preventDefault(){}});
  assert.equal(filename,"hwmonitoring-full.xlsx");
  filename = "";
  const fullMetrics = $("matrixChoices").querySelectorAll('input[data-unit="%"]');
  fullMetrics[0].checked = true;
  await $("scopeBook").onsubmit({preventDefault(){}});
  assert.equal(filename,"");
  assert.match($("hostError").textContent,/satuan sama/);
  fullMetrics[1].checked = true;
  assert.equal($("metricRangeBox").hidden,false);
  assert.equal($("metricRangeLabel").textContent,"Rentang grafik opsional");
  const fullChartFetch = w.fetch;
  let fullChartParams;
  w.fetch = (input, ...args) => {
    const endpoint = new URL(input,url);
    if (endpoint.pathname === "/api/reports/xlsx") fullChartParams = endpoint.searchParams;
    return fullChartFetch(input,...args);
  };
  try {
    $("metricRange").value = "5m";
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(fullChartParams.get("scope"),"full");
    assert.equal(fullChartParams.get("range"),"5m");
  } finally {
    w.fetch = fullChartFetch;
    $("metricRange").value = "24h";
  }
  assert.equal(filename,"hwmonitoring-full.xlsx");
  assert.equal($("hostError").textContent,"");
  const fullUrl = url + "/api/reports/xlsx?" + new URLSearchParams({
    scope:"full",site:"ci",host:$("bookHost").value
  });
  assert.equal((await fetch(fullUrl)).status,401);
  const fullViewer = await fetch(fullUrl,{headers:{Authorization:"Bearer " + process.env.VIEWER_TOKEN}});
  assert.equal(fullViewer.status,200);
  await fullViewer.arrayBuffer();
  console.log("PASS full workbook form, optional metrics, Viewer and anonymous denial");
  const exportedFixtureHost = $("bookHost").value;
  $("bookScope").value = "group";
  await $("bookScope").onchange();
  assert.equal($("groupBox").hidden,false);
  assert.equal($("bookHost").required,false);
  const groupInputs = $("groupChoices").querySelectorAll("input");
  assert.ok(groupInputs.length > 0);
  groupInputs[0].checked = true;
  filename = "";
  await $("scopeBook").onsubmit({preventDefault(){}});
  assert.equal(filename,"");
  assert.match($("hostError").textContent,/2–50/);
  if (groupInputs.length >= 2) {
    groupInputs[1].checked = true;
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(filename,"hwmonitoring-group.xlsx");
  }
  const temporaryHost = w.document.createElement("input");
  temporaryHost.type = "checkbox";
  temporaryHost.value = "synthetic-peer";
  temporaryHost.checked = true;
  $("groupChoices").append(temporaryHost);
  if (groupInputs.length >= 2) groupInputs[1].checked = false;
  $("groupChoices").onchange();
  assert.equal($("findMetrics").disabled,false);
  const originalLookup = w.fetch;
  let finishLookup;
  try {
    let calls = 0;
    w.fetch = async (path,options) => {
      if (!path.startsWith("/api/reports/metrics?")) return originalLookup(path,options);
      calls++;
      if (calls === 2) await new Promise(resolve=>{finishLookup=resolve;});
      return Response.json([{name:"CPU",unit:"%"}]);
    };
    await $("findMetrics").onclick();
    assert.equal($("commonMetrics").options[0].value,"CPU");
    assert.equal(calls,1);
    const late = $("findMetrics").onclick();
    temporaryHost.checked = false;
    $("groupChoices").onchange();
    finishLookup();
    await late;
    assert.equal($("commonMetrics").options.length,0);
    assert.equal($("findMetrics").disabled,true);
  } finally { w.fetch = originalLookup; }
  temporaryHost.remove();
  const viewerMetrics = await fetch(url + "/api/reports/metrics?site=ci&hosts=fixtureA,fixtureB", {
    headers:{Authorization:"Bearer " + process.env.VIEWER_TOKEN}
  });
  assert.equal(viewerMetrics.status,200);
  console.log("PASS shared metric picker, single request, stale response and Viewer access");
  $("groupMetric").value = "metric";
  $("bookSite").onchange();
  assert.equal($("groupMetric").value,"");
  assert.equal($("groupChoices").querySelectorAll("input:checked").length,0);
  $("bookScope").value = "full_regex";
  await $("bookScope").onchange();
  assert.equal($("bookPattern").hidden,false);
  assert.equal($("bookHost").closest("label").hidden,true);
  filename = "";
  await $("scopeBook").onsubmit({preventDefault(){}});
  assert.equal(filename,"");
  assert.match($("hostError").textContent,/pola/);
  // Match an actual host from the selected site rather than a metrics stub.
  const fixturePattern = "^" + exportedFixtureHost.replace(/[.*+?^${}()|[\]\\]/g,"\\$&") + "$";
  $("bookRegex").value = fixturePattern;
  const regexFetch = w.fetch;
  let regexQuery;
  w.fetch = (input, ...args) => {
    const endpoint = new URL(input,url);
    if (endpoint.pathname === "/api/reports/xlsx") regexQuery = endpoint.searchParams;
    return regexFetch(input,...args);
  };
  try {
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal($("hostError").textContent,"");
    assert.equal(filename,"hwmonitoring-full_regex.xlsx");
    assert.equal(regexQuery.get("host_regex"),fixturePattern);
    assert.equal(regexQuery.get("scope"),"full");
    assert.equal(regexQuery.has("host"),false);
    assert.equal(regexQuery.has("metric"),false);
    assert.equal(regexQuery.has("range"),false);
    $("bookRegexMetric").value = "CPU";
    filename = "";
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(regexQuery.get("metric"),"CPU");
    assert.match($("hostError").textContent,/jumlah host/);
    assert.equal(filename,"");
    $("bookRegex").oninput();
    assert.equal($("bookRegexMetric").value,"");
  } finally { w.fetch = regexFetch; }
  console.log("PASS regex workbook selector, optional metric and single-host chart rejection");
  $("bookScope").value = "rrd";
  await $("bookScope").onchange();
  assert.equal($("bookHost").required,true);
  assert.equal($("matrixBox").hidden,true);
  assert.match($("bookHint").textContent,/Min, Avg, Peak dan Last/);
  assert.equal($("metricRangeBox").hidden,false);
  assert.equal($("metricRange").value,"24h");
  assert.equal($("metricRange").options.length,14);
  $("metricRange").value = "1460d";
  $("bookHost").value = exportedFixtureHost;
  filename = "";
  await $("scopeBook").onsubmit({preventDefault(){}});
  assert.equal($("hostError").textContent,"");
  assert.equal(filename,"hwmonitoring-rrd.xlsx");
  const statsFetch = w.fetch;
  let statsQuery;
  w.fetch = (input, ...args) => {
    const endpoint = new URL(input,url);
    if (endpoint.pathname === "/api/reports/xlsx") statsQuery = endpoint.searchParams;
    return statsFetch(input,...args);
  };
  try {
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(statsQuery.get("scope"),"rrd");
    assert.equal(statsQuery.get("range"),"1460d");
    assert.equal($("bookDates").hidden,false);
    $("bookFrom").value = day(-1);
    $("bookFrom").oninput();
    assert.equal($("metricRange").disabled,true);
    filename = "";
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(filename,"");
    assert.match($("hostError").textContent,/kedua tanggal/);
    $("bookThrough").value = day(31);
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.match($("hostError").textContent,/maksimal 31 hari/);
    $("bookThrough").value = day(0);
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(filename,"hwmonitoring-rrd.xlsx");
    assert.equal(statsQuery.get("from"),day(-1));
    assert.equal(statsQuery.get("through"),day(0));
    assert.equal(statsQuery.has("range"),false);
    assert.equal($("metricRange").disabled,true);
  } finally { w.fetch = statsFetch; }

  $("bookScope").value = "alerts";
  await $("bookScope").onchange();
  assert.equal($("metricRangeBox").hidden,false);
  assert.equal($("metricRange").disabled,false);
  assert.equal($("bookFrom").value,"");
  assert.equal($("bookThrough").value,"");
  assert.equal($("metricRange").value,"24h");
  assert.equal($("metricRange").querySelector('[value="1460d"]').disabled,true);
  $("metricRange").value = "15m";
  assert.equal($("groupBox").hidden,true);
  assert.equal($("matrixChoices").childElementCount,0);
  assert.equal($("bookHost").required,false);
  $("bookHost").value = "missing-fixture-host";
  filename = "";
  await $("scopeBook").onsubmit({preventDefault(){}});
  assert.match($("hostError").textContent,/Tidak ada data/);
  assert.equal(filename,"");
  assert.equal($("downloadScope").disabled,false);
  const occurrenceFetch = w.fetch;
  const occurrenceQueries = [];
  w.fetch = (input, ...args) => {
    const endpoint = new URL(input,url);
    if (endpoint.pathname === "/api/reports/xlsx") occurrenceQueries.push(endpoint.searchParams);
    return occurrenceFetch(input,...args);
  };
  try {
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(occurrenceQueries[0].get("range"),"15m");
    $("bookFrom").value = "2020-02-29";
    $("bookThrough").value = "2020-02-29";
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(occurrenceQueries[1].has("range"),false);
    assert.equal(occurrenceQueries[1].get("from"),"2020-02-29");
  } finally { w.fetch = occurrenceFetch; }
  w.HTMLAnchorElement.prototype.click = oldClick;
  console.log("PASS report scope selector, viewer download, anonymous denial and empty host");
  $("modal").close();
  console.log("PASS DOM site report and inventory");
  $("status").value = "WARN";
  $("q").value = "Memory";
  $("savedViews").click();
  $("viewName").value = "CI warn";
  $("viewSave").requestSubmit();
  assert.match($("viewEntries").textContent, /CI warn/);
  $("status").value = "";
  $("q").value = "";
  $("viewEntries").querySelector("button").click();
  assert.equal($("scope").value, "ci");
  assert.equal($("status").value, "WARN");
  assert.equal($("q").value, "Memory");
  await wait(() => !$("pageCsv").disabled);
  w.HTMLAnchorElement.prototype.click = function() {
    assert.equal(this.download, "hwmonitoring-services-1.csv");
  };
  csv = null;
  $("pageCsv").click();
  assert.ok(csv);
  const pageText = await new Promise((resolve, reject) => {
    const reader = new w.FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsText(csv);
  });
  assert.match(pageText, /site,host,service,state,value,unit,seen/);
  assert.match(pageText, /"Memory","WARN"/);
  $("savedViews").click();
  $("viewEntries").querySelector("button:last-child").click();
  assert.equal($("viewEntries").querySelector("button"), null);
  $("modal").close();
  console.log("PASS saved view round-trip and filtered page CSV");
  const sendBulk = (key, payload) => fetch(url + "/api/bulk", {
    method:"POST", headers:{"Authorization":"Bearer " + key,"Content-Type":"application/json"},
    body:JSON.stringify(payload)
  });
  const denied = await sendBulk(process.env.VIEWER_TOKEN, {
    request_id:"0".repeat(32),action:"ack",note:"not allowed",start:0,minutes:0,
    targets:[{id:1,changed:"old",revision:0}]
  });
  assert.equal(denied.status, 403);
  assert.equal($("bulkOpen").disabled, true);
  $("selectPage").click();
  assert.equal($("bulkOpen").disabled, false);
  $("bulkOpen").click();
  $("bulkAction").value = "downtime";
  $("bulkAction").onchange();
  $("bulkNote").value = "CI planned maintenance";
  $("bulkForm").requestSubmit();
  assert.ok($("bulkList").textContent.includes("Memory"));
  assert.ok(!$("rows").querySelector(".maintenance"));
  $("bulkConfirm").click();
  await wait(() => $("content").textContent.includes("Berhasil") && $("rows").querySelector(".maintenance"));
  $("modal").close();
  $("rows").querySelector(".pick").click();
  $("bulkOpen").click();
  $("bulkAction").value = "cancel";
  $("bulkAction").onchange();
  $("bulkNote").value = "CI end";
  $("bulkForm").requestSubmit();
  $("bulkConfirm").click();
  await wait(() => $("content").textContent.includes("Berhasil") && !$("rows").querySelector(".maintenance"));
  $("modal").close();
  console.log("PASS viewer denial, preview, schedule and cancel downtime");
  $("menuSearch").click();
  $("menuFilter").value = "collector";
  $("menuFilter").dispatchEvent(new w.Event("input"));
  const lookup = Array.from($("destinations").querySelectorAll("button"))
    .find(b => b.textContent.startsWith("Cari host"));
  lookup.click();
  await wait(() => $("matrixRows").textContent.includes("collector"));
  assert.equal($("viewTitle").textContent, "All Hosts");
  assert.equal($("hostQ").value, "collector");
  const device = Array.from($("matrixRows").rows)
    .find(tr => tr.cells[1].querySelector("button").textContent === "collector");
  const counts = Array.from(device.cells).slice(3,7).map(td => Number(td.textContent));
  assert.equal(counts.reduce((a,b) => a+b, 0), Number(device.cells[7].textContent));
  const bucket = device.querySelector("button[data-state]");
  bucket.click();
  await wait(() => $("hostServices"));
  const items = $("hostServices").querySelectorAll("button");
  assert.equal(items.length, Number(bucket.textContent));
  assert.ok(Array.from(items).every(button => button.textContent.includes(bucket.dataset.state)));
  $("serviceFilter").value = "no-match-unlikely-654321";
  $("serviceFilter").dispatchEvent(new w.Event("input"));
  assert.equal($("hostServices").querySelector("button"), null);
  $("serviceState").value = "";
  $("serviceState").dispatchEvent(new w.Event("change"));
  $("serviceFilter").value = "cpu";
  $("serviceFilter").dispatchEvent(new w.Event("input"));
  const cpuRow = $("hostServices").querySelector("button");
  assert.match(cpuRow.textContent, /CPU/i);
  cpuRow.click();
  await wait(() => $("backServices"));
  $("backServices").click();
  assert.equal($("serviceFilter").value, "cpu");
  assert.equal($("serviceState").value, "");
  $("modal").close();
  assert.equal($("hostQ").value, "collector");
  console.log("PASS All Hosts search, state counts and filtered drilldown");
  $("menuSetup").click();
  Array.from($("destinations").querySelectorAll("button"))
    .find(b => b.textContent === "Host dan discovery").click();
  assert.equal($("menuSetup").getAttribute("aria-current"), "page");
  assert.equal($("crumbRoot").textContent, "Setup");
  assert.equal($("crumbGroup").textContent, "Hosts");
  assert.equal(w.document.querySelectorAll("#rail [aria-current]").length,1);
  assert.equal($("goHosts").hasAttribute("aria-current"),false);
  assert.equal($("viewTitle").textContent, "Host management");
  await wait(() => $("hostRows").textContent.includes("collector"));
  const collector = [...$("hostRows").children].find(
    (tr) => tr.cells[0].textContent.trim() === "collector",
  );
  collector.querySelector("button").click();
  await wait(() => $("modal").open && $("inventory"));
  assert.ok($("inventory").textContent.includes("CPU.iowait"));
  assert.match($("inventoryTree").textContent, /Prosesor/);
  assert.match($("inventoryTree").textContent, /CPU.iowait/);
  assert.equal($("inventoryTree").querySelectorAll("details strong").length,
    $("inventory").rows.length);
  const blank = w.inventoryTree({last_seen:null}, []);
  assert.match(blank, /PENDING/);
  assert.match(blank, /Belum ada data/);
  const fixture = w.document.createElement("div");
  const categories = {"Info_CPU":"Prosesor","Health_RAM":"Memori","Info_RAM_Usage":"Memori",
    "Storage_Health_NVMe":"Penyimpanan","Health_Storage (SSD)":"Penyimpanan",
    "Info_Network_eth0":"Jaringan","Info_OS":"Sistem dan aplikasi","Health_Battery":"Sensor"};
  fixture.innerHTML = w.inventoryTree({last_seen:null},Object.keys(categories).map(name=>
    ({name,value:1,unit:"count",lifecycle:"active"})));
  const entries = fixture.querySelectorAll("details details strong");
  assert.equal(entries.length,Object.keys(categories).length);
  for (const label of entries) {
    const title = label.closest("details").querySelector("summary").textContent;
    assert.equal(title.split(" · ")[0],categories[label.textContent]);
  }
  console.log("PASS cmkagent Linux and Windows inventory branches");
  fixture.innerHTML = w.assetTree({stale:true, received_at:"2026-01-01T00:00:00Z",
    data:{model:"<b>fixture</b>", memory_kib:8388608, packages:[]}});
  assert.equal(fixture.querySelector("b"), null);
  assert.match(fixture.textContent, /STALE/);
  assert.match(fixture.textContent, /8.00 GiB/);
  w.document.body.append(fixture);
  w.bindPackages(Array.from({length:51}, (_,i) => ["package-" + i,"v1"]));
  assert.equal($("packageList").children.length, 50);
  $("packageNext").click();
  assert.equal($("packageList").children.length, 1);
  $("packageSearch").value = "package-23";
  $("packageSearch").oninput();
  assert.equal($("packageList").textContent, "package-23 · v1");
  fixture.remove();
  console.log("PASS inventory tree, pending host, package search and pagination");
  // Other discoveries (for example Swap) can still be awaiting approval.
  const extra = () =>
    [...$("inventory").children].find(
      (tr) => tr.cells[0].textContent === "CPU.iowait",
    );
  const decision = (choice) =>
    extra().querySelector('[data-choice="' + choice + '"]');
  assert.match($("acceptAll").textContent, /Accept All \([1-9]/);
  const findService = q => {
    $("discoveryQuery").value = q;
    $("discoveryQuery").oninput();
  };
  findService("missing-xyz-999");
  assert.equal($("discoveryEmpty").hidden,false);
  assert.match($("acceptScope").textContent,/termasuk [1-9][0-9]* di luar filter/);
  const acceptItems = () => [...$("acceptReview").querySelectorAll("li")];
  assert.ok(acceptItems().length && acceptItems().every(li=>li.textContent.endsWith("di luar filter")));
  const totalPending = acceptItems().length;
  findService("CPU.IOWAIT");
  assert.equal(acceptItems().length,totalPending);
  assert.ok(acceptItems().some(li=>li.textContent==="CPU.iowait"));
  console.log("PASS Accept All review retains hidden services and labels filter scope");
  assert.equal(extra().hidden,false);
  assert.equal($("discoveryEmpty").hidden,true);
  assert.match($("discoveryCount").textContent,/^1 dari /);
  decision("active").click();
  await wait(() => extra().cells[1].textContent === "active");
  assert.equal(decision("active"), null);
  const life = key => $("discoveryFilters").querySelector('[data-life="' + key + '"]');
  life("ignored").click();
  assert.equal(extra().hidden,true);
  life("active").click();
  assert.equal(extra().hidden,false);
  extra().querySelector("[data-history]").click();
  await wait(() => $("backServices") && $("trendPanel"));
  assert.match($("backServices").textContent,/Service discovery/);
  $("backServices").click();
  await wait(() => $("inventory") && $("discoveryFilters"));
  assert.equal(life("active").getAttribute("aria-pressed"),"true");
  assert.equal($("discoveryQuery").value,"CPU.IOWAIT");
  $("clearDiscovery").click();
  assert.equal($("discoveryQuery").value,"");
  assert.equal(life("").getAttribute("aria-pressed"),"true");
  for (const role of ["viewer","operator"]) {
    w.document.body.dataset.role = role;
    await w.discover(collector.dataset.i);
    const html = w.hostCard({id:5,host_id:8,site:"ci",host:"example",service:"CPU",state:"OK"});
    assert.equal(html.includes("data-book="),role==="operator");
    const link = extra().querySelector("[data-history]");
    assert.ok(link && w.getComputedStyle(link).display !== "none");
    assert.equal($("inventory").querySelector("[data-choice]"),null);
    assert.equal($("acceptAll"),null);
  }
  {
    const originalFetch = w.fetch;
    const path = "/api/hosts/123";
    const host = {id:123, site:"lab", host:"fixture", mode:"pull", status:"enabled",
      revision:1, dynamic_pull_endpoint:"192.168.250.10:6557"};
    const services = [{id:1, name:"CPU", lifecycle:"new", decision:"new", misses:0, state:"OK"}];
    const sample = {...host, alias:"", freshness:"online", states:{}, active:0};
    assert.match(w.matrixRow(sample), /192\.168\.250\.10:6557/);
    assert.doesNotMatch(w.matrixRow({...sample, mode:"push"}), /pullAddress/);
    assert.doesNotMatch(w.matrixRow({...sample, dynamic_pull_endpoint:"<b>"}), /<b>/);
    let state = "unregistered", reads = 0, polls = 0, revision = 1, release;
    const submissions = [];
    services[0].seen = "2026-01-01T00:00:00Z";
    w.fetch = async (url, opts) => {
      if (url === path) return Response.json({host, services, cmkagent:true, inventory:null});
      if (url === path + "/accept-all") {
        submissions.push(JSON.parse(opts.body));
        services.push({id:2, name:"Memory", lifecycle:"new", decision:"new", misses:0,
          state:"OK", seen:"2026-01-01T00:00:01Z"});
        return new Response(null, {status:409});
      }
      if (url === path + "/agent-enrollment") {
        reads++;
        if (state === "delayed") return new Promise(resolve => {
          release = () => resolve(Response.json({status:"registered", revision}));
        });
        if (state === "offline") return new Response(null, {status:503});
        return Response.json(w.document.body.dataset.role === "admin"
          ? {status:state, revision} : {status:state});
      }
      if (url === path + "/poll") {
        polls++;
        return new Response(null, {status:409});
      }
      return originalFetch(url, opts);
    };
    try {
      w.document.body.dataset.role = "viewer";
      await w.discover(123);
      assert.equal($("poll"), null);
      assert.equal($("pullReadiness"), null);
      assert.equal(reads, 0);
      w.document.body.dataset.role = "operator";
      await w.discover(123);
      await wait(() => $("pullReadiness")?.textContent.includes("Belum terdaftar"));
      assert.equal($("poll").disabled, true);
      assert.equal($("acceptAll"), null);
      state = "registered";
      await w.discover(123);
      await wait(() => $("pullReadiness")?.textContent.includes("memerlukan admin"));
      assert.equal($("poll").disabled, false);
      w.document.body.dataset.role = "admin";
      state = "delayed";
      await w.discover(123);
      assert.equal($("poll").disabled, true);
      assert.equal($("poll").getAttribute("aria-describedby"), "pullReadiness");
      $("poll").click();
      for (state of ["pending", "revoked", "stale", "invalid", "disabled", "offline", "unknown"]) {
        await w.discover(123);
        await wait(() => !$("pullReadiness").textContent.includes("Memeriksa"));
        assert.equal($("poll").disabled, true);
        $("poll").click();
      }
      release();
      await new Promise(resolve => setTimeout(resolve, 0));
      assert.equal($("poll").disabled, true);
      assert.equal(polls, 0);
      state = "registered";
      revision = 2;
      await w.discover(123);
      await wait(() => $("pullReadiness").textContent.includes("Konfigurasi host berubah"));
      assert.equal($("poll").disabled, true);
      revision = 1;
      await w.discover(123);
      await wait(() => $("pullReadiness")?.textContent.includes("Accept All"));
      assert.equal($("poll").disabled, false);
      $("discoveryQuery").value = "CPU";
      $("discoveryQuery").oninput();
      // The certificate can be revoked after the readiness check.
      state = "revoked";
      $("poll").click();
      $("poll").click();
      await wait(() => $("pollConflict") && $("pullReadiness").textContent.includes("dicabut"));
      assert.equal($("poll").disabled, true);
      assert.equal($("acceptConflict"), null);
      assert.equal($("discoveryQuery").value, "CPU");
      assert.equal(polls, 1);
      assert.equal(submissions.length, 0);
      state = "registered";
      $("reloadHost").click();
      await wait(() => !$("pollConflict") && !$("poll").disabled);
      assert.equal(polls, 1);
      assert.equal($("discoveryQuery").value, "CPU");
      console.log("PASS Rescan conflict refreshes revoked identity without retry or acceptance");
      $("acceptAll").click();
      await wait(() => $("acceptConflict") && $("pullReadiness").textContent.includes("Accept All"));
      assert.deepEqual(submissions, [{revision:1, ids:[1], seen:[services[0].seen]}]);
      assert.equal($("discoveryQuery").value, "CPU");
      assert.equal($("acceptReview").open, true);
      assert.match($("acceptReview").textContent, /Memory.*di luar filter/);
      assert.equal($("acceptAll").textContent,"Accept All (2)");
      const previousReads = reads;
      host.dynamic_pull_endpoint = null;
      await w.discover(123);
      assert.equal($("pullReadiness"), null);
      assert.equal($("poll").disabled, false);
      host.mode = "push";
      await w.discover(123);
      assert.equal($("pullReadiness"), null);
      assert.equal($("poll"), null);
      assert.equal(reads, previousReads);
      console.log("PASS dynamic Pull Rescan waits for mTLS and ignores stale responses");
    } finally {
      w.fetch = originalFetch;
    }
  }
  {
    const originalFetch = w.fetch;
    const binding = "/api/hosts/123/agent-enrollment";
    let status = "unregistered";
    let lastRequest;
    const fixturePin = "ab".repeat(32);
    w.fetch = async (path, opts) => {
      if (!path.startsWith(binding)) return originalFetch(path, opts);
      if (opts.method === "GET") {
        return Response.json(w.document.body.dataset.role === "admin"
          ? {status, revision:7, ...(status === "stale" ? {stale_revision:5} : {}), leaf_pin:fixturePin, uuid:"synthetic-agent",
             receiver:"10.73.0.20:8001", receiver_pin:"cd".repeat(32)}
          : {status, expires_at:null});
      }
      lastRequest = {path, body:JSON.parse(opts.body)};
      if (path === binding + "/revoke") {
        status = "revoked";
        return new Response(null, {status:204});
      }
      status = "pending";
      return Response.json({token:"e." + "a".repeat(64), ttl_seconds:300});
    };
    try {
      w.document.body.dataset.role = "operator";
      await w.agentEnrollment(123, "site-a / fixture <b>", () => {});
      assert.equal($("agentEnrollmentStatus").textContent,"Belum terdaftar");
      assert.match($("agentEnrollmentHelp").textContent,/isolasi sertifikat antar-site/);
      assert.equal($("agentIdentity").querySelector("b"),null);
      assert.equal($("agentEnrollmentAction"),null);
      assert.equal($("agentReceiverInfo").hidden,true);
      assert.equal($("agentTokenBox").hidden,true);

      w.document.body.dataset.role = "admin";
      status = "stale";
      await w.agentEnrollment(123, "site-a / fixture", () => {});
      assert.equal($("agentEnrollmentAction").textContent,"Cabut sertifikat lama");
      const originalConfirm = w.confirm;
      try {
        w.confirm = () => false;
        await $("agentEnrollmentAction").onclick();
        assert.equal(lastRequest, undefined);
        w.confirm = () => true;
        await $("agentEnrollmentAction").onclick();
        assert.deepEqual(lastRequest, {
          path:binding + "/revoke", body:{revision:7, stale_revision:5, leaf_pin:fixturePin}
        });
      } finally {
        w.confirm = originalConfirm;
      }
      assert.equal($("agentEnrollmentStatus").textContent,"Dicabut");
      assert.equal($("agentReceiverInfo").hidden,false);
      assert.equal($("agentReceiverAddress").textContent,"10.73.0.20:8001");
      assert.equal($("agentReceiverPin").textContent,Array(32).fill("CD").join(":"));
      assert.equal($("agentEnrollmentAction").textContent,"Terbitkan token pengganti");
      await $("agentEnrollmentAction").onclick();
      assert.deepEqual(lastRequest, {
        path:binding + "/recover", body:{revision:7, ttl_seconds:300, leaf_pin:fixturePin}
      });
      assert.equal($("agentEnrollmentStatus").textContent,"Menunggu agen");
      assert.equal($("agentEnrollmentToken").value,"e." + "a".repeat(64));
      assert.equal($("agentTokenBox").hidden,false);
      assert.match($("agentEnrollmentHelp").textContent,/Muat ulang/);
      $("modal").close();
      $("modal").dispatchEvent(new w.Event("close"));
      assert.equal($("agentEnrollmentToken").value,"");
      assert.equal($("agentTokenBox").hidden,true);

      // Registration can complete between the token POST and the status GET.
      status = "unregistered";
      await w.agentEnrollment(123, "site-a / fixture", () => {});
      const issue = w.fetch;
      w.fetch = async (path, opts) => {
        const response = await issue(path, opts);
        if (path === binding && opts.method === "POST") status = "registered";
        return response;
      };
      await $("agentEnrollmentAction").onclick();
      assert.equal($("agentEnrollmentStatus").textContent,"Terdaftar");
      assert.equal($("agentReceiverInfo").hidden,true);
      assert.equal($("agentReceiverPin").textContent,"");
      assert.match($("agentEnrollmentHelp").textContent,/Rescan.*Accept All/);
      assert.equal($("agentEnrollmentToken").value,"");
      assert.equal($("agentTokenBox").hidden,true);
      $("modal").close();
    } finally {
      w.fetch = originalFetch;
    }
    console.log("PASS mTLS agent UI RBAC, recovery and token clearing");
  }
  w.document.body.dataset.role = "admin";
  await w.discover(collector.dataset.i);
  console.log("PASS discovery search, filter round-trip and read-only history controls");
  decision("ignored").click();
  await wait(() => extra().cells[1].textContent === "ignored");
  $("modal").close();
  {
    const originalFetch = w.fetch;
    const policy = {site:"LAB", cidrs:["192.168.250.0/29", "192.168.250.8/31", "192.168.250.12/32"], ports:["6557"]};
    let release;
    w.fetch = (path, opts) => path === "/api/pull-policy"
      ? new Promise(resolve => { release = () => resolve(Response.json(policy)); })
      : originalFetch(path, opts);
    try {
      w.editHost();
      $("siteName").value = "other";
      $("hostName").value = "synthetic";
      $("pullIPv4").value = "192.168.250.7";
      $("hostForm").requestSubmit();
      assert.equal($("hostPolicyHint").hidden, true);
      release();
      await wait(() => !$("hostPolicyHint").hidden);
      assert.match($("hostPolicyHint").textContent, /site.*LAB.*IPv4.*port.*6557/);
      assert.equal($("pullPort").value, "6556");
      assert.equal($("applyHost").disabled, false);
      $("reviseHost").click();
      $("siteName").value = "LAB";
      $("pullPort").value = "6557";
      for (const last of [0, 1, 6, 7, 8, 9, 10, 12, 13]) {
        $("pullIPv4").value = "192.168.250." + last;
        $("hostForm").requestSubmit();
        assert.match($("hostPolicyHint").textContent,
          [1, 6, 8, 9, 12].includes(last) ? /sesuai izin/ : /Di luar izin.*IPv4/);
        $("reviseHost").click();
      }
      $("mode").value = "push";
      $("mode").dispatchEvent(new w.Event("change"));
      $("hostForm").requestSubmit();
      assert.equal($("hostPolicyHint").hidden, true);
      $("discardHost").click();
    } finally {
      w.fetch = originalFetch;
    }
  }
  {
    const originalFetch = w.fetch;
    const sent = [];
    w.fetch = async (path, opts) => {
      if (path === "/api/pull-policy") {
        return Response.json({site:"LAB", cidrs:["192.168.250.10/31"], ports:["6557"]});
      }
      if (path === "/api/hosts" && opts.method === "POST") {
        sent.push(JSON.parse(opts.body));
        return new Response(null, {status:422});
      }
      return originalFetch(path, opts);
    };
    try {
      w.editHost();
      await wait(() => $("pullPort").value === "6557");
      $("siteName").value = "LAB";
      $("hostName").value = "mapped-node";
      $("hostForm").requestSubmit();
      assert.equal($("hostPreview").hidden, false);
      assert.match($("hostImpact").textContent, /pemetaan site dan hostname/);
      $("applyHost").click();
      await wait(() => sent.length === 1 && !$("applyHost").disabled);
      assert.deepEqual(sent[0], {site:"LAB", host:"mapped-node", alias:"", mode:"pull", status:"enabled"});
      assert.match($("hostError").textContent, /terotorisasi/);
      $("reviseHost").click();
      $("pullPort").value = "6558";
      $("pullPort").dispatchEvent(new w.Event("input"));
      $("hostForm").requestSubmit();
      assert.match($("hostError").textContent, /Isi IPv4/);
      assert.equal($("hostPreview").hidden, true);
      $("pullPort").value = "6557";
      $("pullIPv4").value = "192.168.250.10";
      $("hostForm").requestSubmit();
      assert.match($("hostPolicyHint").textContent, /sesuai izin/);
      $("applyHost").click();
      await wait(() => sent.length === 2 && !$("applyHost").disabled);
      assert.equal(sent[1].pull_endpoint, "192.168.250.10:6557");
      $("discardHost").click();
    } finally {
      w.fetch = originalFetch;
    }
    console.log("PASS suggested LAN port supports mapped host and explicit endpoint after denial");
  }
  w.editHost({id: 42, revision: 1, site: "lab", host: "lab-node", alias: "",
    mode: "pull", status: "enabled", dynamic_pull_endpoint: "192.168.250.10:6557"});
  assert.equal($("pullIPv4").value, "192.168.250.10");
  assert.equal($("pullPort").value, "6557");
  $("hostForm").requestSubmit();
  assert.match($("hostError").textContent, /Tidak ada perubahan/);
  $("pullPort").value = "6556";
  $("hostForm").requestSubmit();
  assert.match($("hostDiff").textContent, /192\.168\.250\.10:6557192\.168\.250\.10:6556/);
  $("reviseHost").click();
  $("mode").value = "push";
  $("mode").dispatchEvent(new w.Event("change", {bubbles:true}));
  $("hostForm").requestSubmit();
  assert.match($("hostDiff").textContent, /192\.168\.250\.10:6557—/);
  $("discardHost").click();
  $("addHost").click();
  assert.equal($("mode").value, "pull");
  assert.equal($("pullNetwork").hidden, false);
  assert.equal($("pullNetwork").disabled, false);
  assert.equal($("pullPort").value, "6556");
  assert.equal($("pullHelp").hidden, false);
  assert.equal($("modeHelp").hidden, true);
  $("mode").value = "push";
  $("mode").dispatchEvent(new w.Event("change", {bubbles:true}));
  assert.equal($("pullNetwork").hidden, true);
  assert.equal($("pullNetwork").disabled, true);
  assert.equal($("modeHelp").hidden, false);
  assert.match($("modeHelp").textContent, /perangkat lapangan/);
  $("mode").value = "pull";
  $("mode").dispatchEvent(new w.Event("change", {bubbles:true}));
  assert.equal($("pullNetwork").hidden, false);
  $("siteName").value = "ui";
  $("hostName").value = "ui-test-01";
  $("pullPort").value = "6557";
  $("hostForm").requestSubmit();
  assert.match($("hostError").textContent, /Isi IPv4/);
  assert.equal($("hostPreview").hidden, true);
  for (const invalid of ["192.168.250.256", "192.168.250.01", "host.invalid"]) {
    $("pullIPv4").value = invalid;
    $("hostForm").requestSubmit();
    assert.match($("hostError").textContent, /Periksa IPv4/);
    assert.equal($("hostPreview").hidden, true);
  }
  $("pullIPv4").value = "192.168.250.10";
  for (const port of ["", "1e3", "6556.0"]) {
    $("pullPort").value = port;
    $("hostForm").requestSubmit();
    assert.match($("hostError").textContent, /Periksa IPv4/);
    assert.equal($("hostPreview").hidden, true);
    assert.equal(w.document.activeElement, $("pullPort"));
  }
  $("pullPort").value = "6557";
  $("hostForm").requestSubmit();
  assert.match($("hostDiff").textContent, /192\.168\.250\.10:6557/);
  $("applyHost").click();
  await wait(() => !$("applyHost").disabled && $("hostError").textContent.includes("terotorisasi"));
  $("reviseHost").click();
  assert.equal($("pullIPv4").value, "192.168.250.10");
  assert.equal($("pullPort").value, "6557");
  $("alias").value = "<b>preview</b>";
  $("hostForm").requestSubmit();
  assert.equal($("hostPreview").hidden, false);
  assert.equal($("hostDiff").querySelector("b"), null);
  assert.match($("hostDiff").textContent, /preview/);
  $("reviseHost").click();
  assert.equal($("hostName").value, "ui-test-01");
  $("alias").value = "Lab";
  $("hostForm").requestSubmit();
  $("discardHost").click();
  assert.equal($("modal").open, false);
  const lookupHost = await fetch(url + "/api/hosts?site=ui&q=ui-test-01", {
    headers: {"Authorization":"Bearer " + process.env.ADMIN_TOKEN}
  });
  assert.equal(lookupHost.status, 200);
  assert.deepEqual(await lookupHost.json(), []);
  $("addHost").click();
  assert.equal($("mode").value, "pull");
  // This fixture has no configured pull target. Explicitly select Push.
  $("mode").value = "push";
  $("mode").dispatchEvent(new w.Event("change", {bubbles:true}));
  $("siteName").value = "ui";
  $("hostName").value = "ui-test-01";
  $("hostForm").requestSubmit();
  $("applyHost").click();
  assert.equal($("applyHost").disabled, true);
  await wait(
    () => $("editHost") && $("content").textContent.includes("ui-test-01"),
  );
  $("editHost").click();
  assert.equal($("mode").value, "push");
  assert.equal($("pullNetwork").hidden, true);
  $("hostForm").requestSubmit();
  assert.match($("hostError").textContent, /Tidak ada perubahan/);
  $("managedStatus").value = "archived";
  $("hostForm").requestSubmit();
  assert.equal($("hostDiff").rows.length, 1);
  assert.match($("hostImpact").textContent, /dinonaktifkan/);
  // Another admin changes the row after preview. The stale draft must not overwrite it.
  const auth = {Authorization: "Bearer " + process.env.ADMIN_TOKEN};
  const currentHost = async () => {
    const response = await fetch(url + "/api/hosts?site=ui&q=ui-test-01", {headers:auth});
    assert.equal(response.status, 200);
    const [record] = await response.json();
    return record;
  };
  const {id,revision,site,host,mode,status} = await currentHost();
  assert.equal(mode, "push");
  const changed = await fetch(url + "/api/hosts", {
    method: "POST", headers: {...auth,"Content-Type":"application/json"},
    body: JSON.stringify({id, revision, site, host, mode, status, alias:"Other admin"})
  });
  assert.equal(changed.status, 200);
  $("applyHost").click();
  await wait(() => $("hostError").textContent.includes("Data sudah berubah"));
  const other = await currentHost();
  assert.equal(other.status, "enabled");
  assert.equal(other.alias, "Other admin");
  $("discardHost").click();
  await w.discover(id);
  $("editHost").click();
  assert.equal($("alias").value, "Other admin");
  $("managedStatus").value = "archived";
  $("hostForm").requestSubmit();
  $("applyHost").click();
  console.log("PASS host preview, discard, explicit apply and stale admin rejection");
  await wait(() => $("hostRows").textContent.includes("archived"));
  await wait(() => $("configHistory") && $("modal").open);
  $("configHistory").click();
  await wait(() => $("content").querySelector("[data-restore]"));
  $("content").querySelector("[data-restore]").click();
  assert.equal($("hostPreview").hidden, false);
  assert.match($("hostDiff").textContent, /archived.*enabled/);
  assert.equal((await currentHost()).status, "archived");
  $("applyHost").click();
  await wait(() => $("configHistory") && $("hostRows").textContent.includes("Other admin"));
  const restoredHost = await currentHost();
  assert.equal(restoredHost.status, "enabled");
  assert.equal(restoredHost.alias, "Other admin");
  assert.equal(restoredHost.revision, other.revision + 2);
  $("modal").close();
  const pickHost = () => $("hostRows").querySelector('tr[data-i="' + id + '"] .hostPick');
  pickHost().click();
  $("folderDraft").click();
  $("folderPath").value = "region/branch";
  $("folderPath").dispatchEvent(new w.Event("input",{bubbles:true}));
  const layers = $("folderLayers").querySelectorAll("fieldset");
  assert.equal(layers.length,3);
  layers[0].querySelector("input").value = "type=server,zone=east";
  layers[1].querySelector("input").value = "zone=west";
  layers[2].querySelectorAll("input")[1].value = "owner=lab,hw.local.Power Supply (1)=%/10/20";
  $("folderCheck").click();
  await wait(() => $("folderResult").querySelectorAll("tbody tr").length === 4);
  assert.match($("folderResult").textContent,/hw\.local\.Power Supply \(1\)%\/10\/20host/);
  assert.match($("folderResult").textContent,/zonewest\/region\/branch/);
  assert.match($("folderResult").textContent,/typeserver\/region/);
  assert.match($("folderResult").textContent,/ownerlabhost/);
  $("folderBaseline").click();
  const branchTags = $("folderLayers").querySelectorAll("fieldset")[1].querySelector("input");
  branchTags.value = "type=server,newtag=demo";
  branchTags.dispatchEvent(new w.Event("input",{bubbles:true}));
  assert.equal($("folderBaseline").disabled,true);
  $("folderCheck").click();
  await wait(() => $("folderResult").querySelector(".folder-diff"));
  const diff = $("folderResult").querySelector(".folder-diff");
  assert.equal(diff.querySelectorAll("li").length,3);
  assert.match(diff.textContent,/zone: west .*→ east/);
  assert.match(diff.textContent,/type: server .*→ server/);
  assert.match(diff.textContent,/newtag: — → demo/);
  $("folderBaseline").click();
  assert.equal($("folderResult").querySelector(".folder-diff"),null);
  $("folderSave").click();
  await wait(() => $("folderNotice").textContent.includes("r1 tersimpan"));
  $("modal").close();
  $("folderDraft").click();
  $("folderLoad").click();
  await wait(() => $("folderNotice").textContent.includes("Draf r1"));
  assert.equal($("folderPath").value,"region/branch");
  assert.equal($("folderSave").disabled,true);
  $("folderCheck").click();
  await wait(() => !$("folderSave").disabled);
  assert.match($("folderResult").textContent,/newtagdemo/);
  assert.match($("folderResult").textContent,/hw\.local\.Power Supply \(1\)%\/10\/20host/);
  $("modal").close();
  const folderRequest = (payload, headers=auth) => fetch(url + "/api/folder-preview", {
    method:"POST",headers:{...headers,"Content-Type":"application/json"},body:JSON.stringify(payload)
  });
  const layer = {name:"region",tags:{type:"server"},attributes:{}};
  const target = {id,revision:restoredHost.revision};
  const draft = {site,targets:[target],folders:[layer],overrides:{name:"",tags:{type:"local"},attributes:{}}};
  const saveFolder = () => fetch(url + "/api/folder-drafts", {
    method:"POST",headers:{...auth,"Content-Type":"application/json"},
    body:JSON.stringify({site,targets:[target],revision:1,save:draft})
  });
  const saves = await Promise.all([saveFolder(),saveFolder()]);
  assert.deepEqual(saves.map(r => r.status).sort(),[200,409]);
  const treeApi = payload => fetch(url + "/api/folder-tree", {
    method:"POST",headers:{...auth,"Content-Type":"application/json"},body:JSON.stringify(payload)
  });
  const expectedTree = await (await treeApi({site})).json();
  const moveTree = {site,source:["region"],destination:["west"],expected:expectedTree};
  assert.equal((await treeApi({...moveTree,destination:["region","loop"]})).status,409);
  assert.equal((await treeApi({...moveTree,destination:["missing","west"]})).status,409);
  assert.equal((await treeApi({...moveTree,site:"different-site"})).status,409);
  const moves = await Promise.all([treeApi(moveTree),treeApi(moveTree)]);
  assert.deepEqual(moves.map(r => r.status).sort(),[200,409]);
  const updatedTree = await (await treeApi({site})).json();
  assert.deepEqual(updatedTree.find(row => row.ids.includes(id)).path,["west"]);
  const responseDraft = await folderRequest(draft);
  assert.equal(responseDraft.status,200);
  assert.deepEqual((await responseDraft.json()).effective.tags.type,{source:"host",value:"local"});
  assert.equal((await folderRequest({...draft,site:"different-site"})).status,409);
  assert.equal((await folderRequest({...draft,targets:[target,target]})).status,400);
  assert.equal((await folderRequest({...draft,targets:[{id,revision}]})).status,409);
  assert.equal((await folderRequest({...draft,folders:[{...layer,name:".."}]})).status,400);
  const validLocal = await folderRequest({...draft, folders:[{...layer,attributes:{"hw.local.Power Supply (1)":"%/10/20"}}]});
  assert.equal(validLocal.status,200);
  assert.deepEqual((await validLocal.json()).thresholds["local:Power Supply (1)"],[10,20,"%"]);
  for (const key of ["hw.local.","hw.local. leading","hw.local.trailing ",
                     "hw.local.bad,key","hw.local.bad=key","hw.local.bad\nkey","bad key",
                     "hw.local."+"a".repeat(92),"hw.metric.Power Supply (1)"]) {
    assert.equal((await folderRequest({...draft,folders:[{...layer,attributes:{[key]:"%/10/20"}}]})).status,400,key);
  }
  assert.equal((await folderRequest({...draft,folders:[{...layer,tags:{"hw.local.Power Supply (1)":"lab"}}]})).status,400);
  console.log("PASS local folder display-name threshold syntax, persistence and invalid key rejection");
  const scheduleDraft = {...draft,folders:[{...layer,attributes:{"hw.service_hours":"1-6/08:00/17:00"}}],
    overrides:{...draft.overrides,attributes:{"hw.service_hours":"1-7/07:30/16:00"}}};
  const scheduleResponse = await folderRequest(scheduleDraft);
  assert.equal(scheduleResponse.status,200);
  assert.deepEqual((await scheduleResponse.json()).service_hours,{
    first_day:1,last_day:7,opens:450,closes:960,label:"Hari ISO 1–7 07:30–16:00",source:"host"});
  for (const value of ["0-7/08:00/17:00","1-8/08:00/17:00","6-1/08:00/17:00","1-5/08:60/17:00",
                      "1-5/18:00/08:00","1-5/08:00/24:01","1-5/8:00/17:00","1-5/08:00/17:00/extra"]) {
    assert.equal((await folderRequest({...draft,folders:[{...layer,attributes:{"hw.service_hours":value}}]})).status,400,value);
  }
  console.log("PASS service calendar preview inheritance and invalid schedule rejection");
  assert.equal((await currentHost()).revision,restoredHost.revision);
  console.log("PASS folder inheritance, overrides, site isolation, stale revisions and unchanged host");
  $("groupHost").click();
  assert.equal($("applyGroup").disabled, true);
  $("groupStatus").value = "paused";
  $("groupStatus").onchange();
  assert.match($("groupPreview").textContent, /enabled → paused/);
  $("applyGroup").click();
  await wait(() => $("content").textContent.includes("1 host berhasil diperbarui"));
  assert.equal((await currentHost()).status, "paused");
  $("modal").close();
  for (const role of ["VIEWER_TOKEN","OPERATOR_TOKEN"]) {
    const headers = {Authorization:"Bearer " + process.env[role], "Content-Type":"application/json"};
    assert.equal((await folderRequest(draft,headers)).status,403);
    const history = await fetch(url + "/api/hosts/" + id + "/history", {headers});
    assert.equal(history.status, 403);
    const selection = JSON.stringify({revision:1,ids:[1],seen:["expired"]});
    const accept = await fetch(url + "/api/hosts/" + id + "/accept-all",
      {method:"POST",headers,body:selection});
    assert.equal(accept.status, 403);
    const group = await fetch(url + "/api/host-changes", {method:"POST",headers,body:"[]"});
    assert.equal(group.status, 403);
  }
  const paused = await currentHost();
  const newTargets = [{id,revision:paused.revision}];
  const folderWrite = (payload,headers=auth) => fetch(url + "/api/folder-drafts", {
    method:"POST",headers:{...headers,"Content-Type":"application/json"},body:JSON.stringify(payload)
  });
  const candidate = {site,targets:newTargets,revision:3,save:{...draft,targets:newTargets}};
  assert.equal((await folderWrite(candidate)).status,200);
  const activateFolder = {...candidate,revision:4,activate:true};
  const changedFolder = {...candidate.save,folders:[{...layer,name:"other"}]};
  assert.equal((await folderWrite({...activateFolder,save:changedFolder})).status,409);
  assert.equal((await folderWrite(activateFolder,{Authorization:"Bearer " + process.env.OPERATOR_TOKEN})).status,403);
  assert.equal((await currentHost()).revision,paused.revision);
  const activations = await Promise.all([folderWrite(activateFolder),folderWrite(activateFolder)]);
  assert.deepEqual(activations.map(r => r.status).sort(),[200,409]);
  assert.equal((await currentHost()).revision,paused.revision + 1);
  assert.equal((await currentHost()).status,"paused");
  console.log("PASS folder activation, content binding, role and concurrency");
  const afterFirst = [{id,revision:paused.revision + 1}];
  const secondDraft = {...changedFolder,targets:afterFirst};
  const secondWrite = {site,targets:afterFirst,save:secondDraft,revision:4};
  assert.equal((await folderWrite(secondWrite)).status,200);
  assert.equal((await folderWrite({...secondWrite,revision:5,activate:true})).status,200);
  const beforeRestore = [{id,revision:paused.revision + 2}];
  const readHistory = async targets => {
    const response = await folderWrite({site,targets});
    assert.equal(response.status,200);
    return (await response.json()).history;
  };
  const oldHistory = await readHistory(beforeRestore);
  assert.deepEqual(oldHistory.map(item => item.active),[true,false]);
  assert.deepEqual(oldHistory.map(item => item.resolved.path),["/other","/region"]);
  assert.equal((await folderWrite({site,targets:afterFirst})).status,409);
  await w.hosts();
  if (!pickHost().checked) pickHost().click();
  $("folderDraft").click();
  $("activeTreeRefresh").click();
  await wait(() => $("activeTreePanel").querySelector("tbody"));
  assert.match($("activeTreePanel").textContent,/\/other/);
  assert.doesNotMatch($("activeTreePanel").textContent,/\/region/);
  $("folderLoad").click();
  await wait(() => $("folderHistory").querySelector("button"));
  $("folderHistory").querySelector("button").click();
  await wait(() => $("folderResult").querySelector(".folder-diff"));
  assert.match($("folderResult").textContent,/other.*→.*region/);
  assert.equal((await currentHost()).revision,paused.revision + 2);
  $("folderSave").click();
  await wait(() => !$("folderActivate").hidden);
  const previousConfirm = w.confirm;
  w.confirm = () => false;
  $("folderActivate").click();
  assert.equal((await currentHost()).revision,paused.revision + 2);
  w.confirm = () => true;
  $("folderActivate").click();
  await wait(() => $("folderForm").hidden);
  w.confirm = previousConfirm;
  const restoredHistory = await readHistory([{id,revision:paused.revision + 3}]);
  assert.deepEqual(restoredHistory.map(item => item.active),[true,false,false]);
  assert.deepEqual(restoredHistory[0].resolved,oldHistory[1].resolved);
  assert.deepEqual(restoredHistory.slice(1).map(item => item.id),oldHistory.map(item => item.id));
  assert.equal((await currentHost()).status,"paused");
  $("modal").close();
  console.log("PASS folder version preview, cancellation, confirmed restore and retained history");
  // A dedicated site exercises rejection of conflicting active definitions,
  // consistent parent inheritance, paused hosts, pagination and site boundaries.
  const activeSite = "folder-active-lab";
  const headers = {...auth,"Content-Type":"application/json"};
  const createActiveHost = async (name, targetSite=activeSite) => {
    const response = await fetch(url + "/api/hosts", {method:"POST",headers,
      body:JSON.stringify({site:targetSite,host:name,alias:"",status:"paused",mode:"push"})});
    assert.equal(response.status,200);
    return response.json();
  };
  const rootHost = await createActiveHost("root");
  const childHost = await createActiveHost("child");
  await createActiveHost("unassigned");
  await createActiveHost("root","folder-other-lab");
  const prepareActive = async (host, folders, revision=0) => {
    const targets = [{id:host.id,revision:host.revision}];
    const save = {site:activeSite,targets,folders,overrides:{name:"",tags:{},attributes:{}}};
    const body = {site:activeSite,targets,save,revision};
    const response = await folderWrite(body);
    assert.equal(response.status,200);
    const saved = await response.json();
    return {...body,revision:saved.revision,activate:true};
  };
  const parent = zone => ({name:"east",tags:{zone},attributes:{}});
  const branch = {name:"branch",tags:{},attributes:{}};
  assert.equal((await folderWrite(await prepareActive(rootHost,[parent("north")]))).status,200);
  const conflicting = await prepareActive(childHost,[parent("south"),branch]);
  assert.equal((await folderWrite(conflicting)).status,409);
  const childAfterRejection = await folderWrite({
    site:activeSite,targets:[{id:childHost.id,revision:childHost.revision}]
  });
  assert.equal(childAfterRejection.status,200);
  const unchangedDraft = await childAfterRejection.json();
  assert.equal(unchangedDraft.revision,conflicting.revision);
  assert.deepEqual(unchangedDraft.history,[]);
  assert.equal((await folderWrite(await prepareActive(childHost,[parent("north"),branch],conflicting.revision))).status,200);
  const liveTree = (selectedSite,after="",headers=auth) => fetch(url + "/api/folder-active?" +
    new URLSearchParams({site:selectedSite,after}),{headers});
  assert.deepEqual(await (await liveTree(activeSite)).json(),{
    rows:[{path:"/east",hosts:2,direct:1,conflicting:false},
          {path:"/east/branch",hosts:1,direct:1,conflicting:false}],unassigned:1});
  assert.deepEqual(await (await liveTree(activeSite,"/east")).json(),{
    rows:[{path:"/east/branch",hosts:1,direct:1,conflicting:false}],unassigned:1});
  assert.deepEqual(await (await liveTree("folder-other-lab")).json(),{rows:[],unassigned:1});
  assert.equal((await liveTree(activeSite,"/..")).status,400);
  assert.equal((await liveTree(activeSite,"",{Authorization:"Bearer " + process.env.VIEWER_TOKEN})).status,403);
  assert.equal((await liveTree(activeSite,"",{Authorization:"Bearer " + process.env.OPERATOR_TOKEN})).status,403);
  const restoredTree = await (await liveTree(site)).json();
  assert(restoredTree.rows.some(row=>row.path==="/region"));
  assert(!restoredTree.rows.some(row=>row.path==="/other"));
  const [raceFirst, raceSecond] = await Promise.all([
    createActiveHost("race-first"),createActiveHost("race-second")
  ]);
  const competing = await Promise.all([
    prepareActive(raceFirst,[{...parent("north"),name:"race"}]),
    prepareActive(raceSecond,[{...parent("south"),name:"race"}])
  ]);
  const results = await Promise.all(competing.map(request => folderWrite(request)));
  assert.deepEqual(results.map(response=>response.status).sort(),[200,409]);
  assert.deepEqual((await (await liveTree(activeSite,"/east/branch")).json()).rows,
    [{path:"/race",hosts:1,direct:1,conflicting:false}]);
  console.log("PASS active folder tree, subtree totals, conflict rejection, concurrent approvals, cursor, site isolation and restore");
  console.log("PASS DOM host restore, grouped preview and admin-only endpoints");
  console.log("PASS DOM host management and service discovery");
  if (process.env.GITHUB_ACTIONS === "true" && process.env.TEST_PULL === "1") {
    await fleetWalk(url, dom.window, $, wait);
    await localAdminFixture();
  }
  dom.window.close();
  browserLayouts();
}
test().catch((e) => {
  console.error(e);
  process.exit(1);
});

// CI-only Compose fixture. Never accept a user-provided destination.
async function fleetWalk(url, w, $, wait) {
  assert.equal(url, "http://127.0.0.1:8080");
  const site = "ui-fleet";
  await Promise.all(Array.from({ length: 8 }, async (_, lane) => {
    for (let i = lane; i < 1000; i += 8) {
      const response = await fetch(url + "/api/ingest", {
        method: "POST", redirect: "error",
        headers: { "Authorization": "Bearer " + process.env.AGENT_TOKEN,
                   "Content-Type": "application/json" },
        body: JSON.stringify({site, host:"fleet-" + String(i).padStart(4,"0"),
          cpu: i % 10 === 0 ? 99 : 35, memory: 50, disk: 40})
      });
      assert.equal(response.status, 204);
    }
  }));
  $("menuSearch").click();
  $("menuFilter").value = "fleet-";
  $("menuFilter").dispatchEvent(new w.Event("input"));
  Array.from($("destinations").querySelectorAll("button"))
    .find(b => b.textContent.startsWith("Cari host")).click();
  await wait(() => $("matrixRows").textContent.includes("fleet-0000"));
  const unique = new Set();
  const elapsed = [];
  for (let i = 0; i < 20; i++) {
    if (i) {
      const before = performance.now();
      $("hostNext").click();
      await wait(() => $("hostPage").textContent === "Page " + (i + 1));
      elapsed.push(performance.now() - before);
    }
    assert.equal($("matrixRows").rows.length, 50);
    for (const row of $("matrixRows").rows) {
      assert.equal(row.cells[2].textContent, site);
      assert.equal(row.cells[7].textContent, "3");
      unique.add(row.cells[1].querySelector("button").textContent);
    }
  }
  assert.equal(unique.size, 1000);
  assert.ok($("hostNext").disabled);
  const crit = $("matrixRows").querySelector('button[data-state="CRIT"]');
  crit.click();
  await wait(() => $("hostServices") && $("hostServices").querySelector("button"));
  assert.equal($("serviceState").value, "CRIT");
  $("hostServices").querySelector("button").click();
  await wait(() => $("backServices") && $("trendPanel").querySelector("circle"));
  $("backServices").click();
  assert.equal($("serviceState").value, "CRIT");
  $("modal").close();
  assert.equal($("hostQ").value, "fleet-");
  assert.equal($("hostPage").textContent, "Page 20");
  assert.ok($("matrixRows").textContent.includes("fleet-0999"));
  console.log("PASS DOM 1000 hosts / 20 pages, CRIT to graph and back, max_page_wait_ms=" +
    Math.max(...elapsed).toFixed(1));
  await w.reports(0,site);
  $("bookScope").value = "group";
  await $("bookScope").onchange();
  const pick = name => Array.from($("groupChoices").querySelectorAll("input")).find(i=>i.value===name);
  assert.ok(pick("fleet-0000"));
  pick("fleet-0000").click();
  assert.match($("groupCount").textContent,/1 host dipilih/);
  assert.equal($("groupNext").disabled,false);
  await $("groupNext").onclick();
  assert.equal($("groupPage").textContent,"Halaman 2");
  assert.ok(pick("fleet-0100"));
  pick("fleet-0100").click();
  assert.match($("groupCount").textContent,/2 host dipilih/);
  assert.match($("groupNames").textContent,/fleet-0000, fleet-0100/);
  await $("groupPrev").onclick();
  assert.equal(pick("fleet-0000").checked,true);
  assert.match($("groupCount").textContent,/2 host dipilih/);
  await $("findMetrics").onclick();
  assert.ok(Array.from($("commonMetrics").options).some(o=>o.value==="CPU"));
  $("groupMetric").value = "CPU";
  const click = w.HTMLAnchorElement.prototype.click;
  let filename = "";
  try {
    w.HTMLAnchorElement.prototype.click = function() {filename=this.download;};
    await $("scopeBook").onsubmit({preventDefault(){}});
    assert.equal(filename,"hwmonitoring-group.xlsx");
  } finally {w.HTMLAnchorElement.prototype.click=click;}
  $("groupClear").click();
  assert.match($("groupCount").textContent,/0 host dipilih/);
  assert.equal($("groupChoices").querySelectorAll("input:checked").length,0);
  assert.equal($("findMetrics").disabled,true);
  await $("bookSite").onchange();
  assert.match($("groupCount").textContent,/0 host dipilih/);
  $("modal").close();
  console.log("PASS 1000-host report picker cross-page selection, common metric, XLSX and reset");
}

function browserLayouts() {
  // Local fixture only. Never put CI credentials into the generated HTML.
  const fs = require("node:fs"), path = require("node:path");
  const dir = fs.mkdtempSync(path.join(require("node:os").tmpdir(), "rustmon-ui-"));
  const source = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
  const widths = [390, 925, 1024, 1440];
  const probe = function () {
    const doc = this.contentDocument, win = this.contentWindow;
    const el = id => doc.getElementById(id);
    const check = (ok, reason) => {
      if (!ok) throw Error(reason);
    };
    try {
      const login = el("login").getBoundingClientRect();
      check(login.width > 0 && login.left >= 0 && login.right <= win.innerWidth, "login bounds");
      el("login").hidden = true;
      el("panel").hidden = false;
      doc.body.dataset.role = "viewer";
      const width = win.innerWidth;
      check(width === Number(this.width), "viewport");
      check(el("summary").hidden === (width <= 1150), "summary");
      for (const role of ["admin","operator","viewer"]) {
        doc.body.dataset.role = role;
        for (const btn of doc.querySelectorAll("#rail button")) {
          const rect = btn.getBoundingClientRect();
          if (role !== "admin" && btn.id === "menuChanges") {
            check(rect.width === 0, "Changes visibility " + role);
            continue;
          }
          check(rect.width > 0 && rect.left >= 0 && rect.right <= width + 1 &&
            rect.bottom <= win.innerHeight + 1, role + " rail " + btn.id);
        }
      }
      el("menuSetup").click();
      check(!/Tambah host|Audit perubahan/.test(el("destinations").textContent), "viewer");
      el("menuClose").click();
      check(doc.activeElement === el("menuSetup"), "menu focus restored");
      check(doc.querySelector("link[rel=icon]").href.startsWith("data:"), "inline icon");
      check(el("workspace").getBoundingClientRect().right <= width + 1, "workspace");
      doc.body.dispatchEvent(new win.KeyboardEvent("keydown", {key:"/", bubbles:true}));
      const box = el("launcher").getBoundingClientRect();
      check(box.width > 0 && box.right <= width + 1 && box.left >= 0, "menu layout");
      check(doc.activeElement === el("menuFilter"), "focus");
      el("menuFilter").value = "<b>lab</b>";
      el("menuFilter").dispatchEvent(new win.Event("input"));
      check(!el("destinations").querySelector("b"), "plain text query");
      win.fetch = async () => { throw Error("fixture"); };
      el("menuFilter").dispatchEvent(new win.KeyboardEvent("keydown", {key:"Enter"}));
      check(!el("launcher").open && el("q").value === "<b>lab</b>", "service lookup");
      this.dataset.result = "pass-" + width;
    } catch (error) { this.dataset.result = "failed-" + this.width + "-" + error.message; }
  };
  try {
    const file = path.join(dir, "check.html");
    const escaped = source.replaceAll("&","&amp;").replaceAll('"',"&quot;");
    fs.writeFileSync(file, '<!doctype html><script>const probe = ' + probe.toString() +
      '</script>' + widths.map(width => '<iframe width="' + width +
      '" height="860" onload="probe.call(this)" srcdoc="' + escaped + '"></iframe>').join(""));
    const output = require("node:child_process").execFileSync("google-chrome",
      ["--headless", "--disable-gpu", "--disable-dev-shm-usage", "--no-first-run",
       "--user-data-dir=" + path.join(dir, "profile"), "--dump-dom", "file://" + file],
      {encoding:"utf8", timeout:30000, maxBuffer:4000000});
    const results = Array.from(output.matchAll(/data-result="([^"]+)"/g), m => m[1]);
    assert.deepEqual(results, widths.map(width => "pass-" + width));
    console.log("PASS Chrome layout and viewer search", results);
  } finally {
    fs.rmSync(dir, {recursive:true, force:true, maxRetries:3});
  }
}

// Only run on the disposable GitHub Actions Compose database.
async function localAdminFixture() {
  const url = "http://127.0.0.1:8080";
  const admin = process.env.ADMIN_TOKEN;
  const password = require("node:crypto").randomBytes(32).toString("hex");
  const post = (body, key) => fetch(url + "/api/local-admin", {
    method:"POST", headers:{"Content-Type":"application/json", ...(key ? {Authorization:"Bearer " + key} : {})},
    body: JSON.stringify(body)
  });
  const login = {username:"hwadmin", password};
  const setup = {...login, confirmation:password};
  assert.equal((await post(login)).status, 401);
  assert.equal((await post(setup)).status, 401);
  assert.equal((await post(setup, process.env.VIEWER_TOKEN)).status, 401);
  assert.equal((await post({...setup,confirmation:"different"}, admin)).status, 400);
  assert.equal((await post({...setup,password:"short",confirmation:"short"}, admin)).status, 400);
  const source = await (await fetch(url)).text();
  for (const first of [true, false]) {
    const browser = new JSDOM(source, {
      url, runScripts:"dangerously",
      beforeParse(w) {
        w.fetch = (path, opts) => fetch(url + path, opts);
        w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
        w.HTMLDialogElement.prototype.close = function () {
          this.open = false;
          this.dispatchEvent(new w.Event("close"));
        };
      }
    });
    try {
      const win = browser.window, el = id => win.document.getElementById(id);
      const until = async predicate => {
        for (let i=0; i<180; ++i) {
          if (predicate()) return;
          await new Promise(resolve => setTimeout(resolve, 50));
        }
        throw Error("local login timeout " + el("localError").textContent + el("error").textContent);
      };
      await until(() => !el("localForm").hidden);
      assert.equal(el("localName").value, "hwadmin");
      assert.equal(el("setupKey").required, first);
      assert.equal(el("repeatPassword").disabled, !first);
      el("localPassword").value = password;
      if (first) {
        el("setupKey").value = admin;
        el("repeatPassword").value = "incorrect";
        el("localForm").requestSubmit();
        assert.match(el("localError").textContent, /belum sama/);
        el("repeatPassword").value = password;
      }
      el("localForm").requestSubmit();
      await until(() => !el("panel").hidden && !el("hostMatrix").hidden && el("matrixRows").rows.length);
      assert.match(el("role").textContent, /ADMIN.*hwadmin/);
      for (const id of ["setupKey","localPassword","repeatPassword"]) assert.equal(el(id).value, "");

      assert.equal(el("authSettings").hidden, false);
      assert.equal(el("totpSettings").hidden, false);
      if (!first) {
        const realFetch = win.fetch;
        let sent;
        const generated = Array.from({length:8}, (_,i) => "fixture-recovery-" + i);
        win.fetch = async (path, options) => {
          if (path === "/api/auth-policy") {
            const status = {revision:7, google_oidc_enabled:true, totp_enabled:false};
            if (options.method === "POST") sent = JSON.parse(options.body);
            return Response.json(status);
          }
          if (path === "/api/auth/totp/enroll") {
            return Response.json(options.method === "POST" ?
              {enrollment:"fixture-pending", secret:"FIXTURESECRET"} :
              {configured:true, enabled:false, enrolled:false});
          }
          if (path === "/api/auth/totp/confirm") {
            assert.deepEqual(JSON.parse(options.body), {enrollment:"fixture-pending",code:"123456"});
            return Response.json({recovery_codes:generated});
          }
          return realFetch(path, options);
        };
        try {
          el("authSettings").click();
          await until(() => !el("authPolicyForm").hidden);
          assert.equal(el("authGoogleToggle").checked, true);
          assert.equal(el("authTotpToggle").checked, false);
          assert.equal(el("authFactorLabel").hidden, true);
          el("authPassword").value = "fixture-reauthentication";
          el("authPolicyForm").requestSubmit();
          await until(() => el("authMessage").textContent.includes("sudah sesuai"));
          assert.deepEqual(sent, {revision:7,google_oidc_enabled:true,totp_enabled:false,password:"fixture-reauthentication"});
          assert.equal(el("authPassword").value, "");
          el("authClose").click();
          el("totpSettings").click();
          await until(() => !el("totpBegin").hidden);
          el("totpBegin").click();
          await until(() => !el("totpConfirmForm").hidden);
          assert.equal(el("totpSecret").value,"FIXTURESECRET");
          el("totpEnrollCode").value = "123456";
          el("totpConfirmForm").requestSubmit();
          await until(() => !el("totpRecoveryLabel").hidden);
          assert.equal(el("totpSecret").value,"");
          assert.equal(el("totpRecovery").value,generated.join("\n"));
          el("totpClose").click();
          assert.equal(el("totpRecovery").value,"");
        } finally {
          win.fetch = realFetch;
        }
      }
      await win.api("logout", {});
      await assert.rejects(win.api("audit"), /Token tidak valid/);
    } finally { browser.window.close(); }
    if (first) {
      assert.equal((await post(setup, admin)).status, 409);
      assert.equal((await post({...login,password:"wrong"})).status, 401);
    }
  }
  console.log("PASS hwadmin first-use, confirmation, no reactivation, All Hosts, login and logout");
}

