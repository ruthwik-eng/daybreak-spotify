const $ = id => document.getElementById(id);
const days = ["monday","tuesday","wednesday","thursday","friday","saturday","sunday"];
const label = day => day[0].toUpperCase() + day.slice(1);
const likedUri="spotify:collection:tracks", likedUrl="https://open.spotify.com/collection/tracks";
const seconds = ms => Math.floor(ms/60000) + ":" + String(Math.floor(ms/1000)%60).padStart(2,"0");
const shortTime = date => date.toLocaleTimeString("en-US",{hour:"numeric",minute:"2-digit"});
function uri(value) {
  if([likedUri,likedUrl].includes(value.trim())) return likedUri;
  const match = value.trim().match(/^(?:spotify:playlist:|https:\/\/open\.spotify\.com\/(?:intl-[a-z]+\/)?playlist\/)([0-9a-zA-Z]{22})(?:[/?#].*)?$/);
  return match ? "spotify:playlist:" + match[1] : "";
}
function show(id, text, error=false) {
  $(id).textContent = text;
  $(id).classList.toggle("error", error);
}
function samePlan(a,b) {
  return a && b && a.fallback === b.fallback && a.lateMinutes === b.lateMinutes &&
    days.every(d => ["enabled","time","playlist"].every(k => a.days[d][k] === b.days[d][k]));
}
function buildRows() {
  for (const d of days) {
    const day = label(d);
    // Only fixed weekday labels enter this HTML. Cloud values are assigned as properties.
    $("times").insertAdjacentHTML("beforeend",'<div class="row"><label for="time-'+d+'">'+day+
      '</label><input type="time" id="time-'+d+'" required><input type="checkbox" role="switch" aria-label="Enable '+day+'" id="on-'+d+'"></div>');
    $("uris").insertAdjacentHTML("beforeend",'<div class="row"><label for="uri-'+d+'">'+day+
      '</label><input type="text" id="uri-'+d+'" autocomplete="off" spellcheck="false" required><a id="link-'+d+'" target="_blank" rel="noopener noreferrer">Open</a></div>');
    $("uri-"+d).oninput = () => {
      const id = uri($("uri-"+d).value).split(":")[2];
      if (id) $("link-"+d).href = id==="tracks" ? likedUrl : "https://open.spotify.com/playlist/" + id;
      else $("link-"+d).removeAttribute("href");
    };
  }
  for(let n=0; n<=30; n++) $("late").add(new Option(n ? n+" min" : "Scheduled minute only", n));
}
buildRows();
for(const btn of document.querySelectorAll("nav button")) btn.onclick = () => {
  const tab = btn.dataset.tab;
  for(const other of document.querySelectorAll("nav button"))
    other.setAttribute("aria-pressed",String(other === btn));
  for(const panel of ["player","schedule","playlists","health"]) $(panel).hidden = panel !== tab;
  $("planner").hidden = !["schedule","playlists"].includes(tab);
};

// Enhanced LRC uses <mm:ss.xx> for words. Preserve spaces so wrapping still
// follows the original text, including when a timestamp splits a word.
function splitCue(text,offset){
  const parts=text.split(/(<\d{1,3}:[0-5]\d(?:[.:]\d{1,3})?>)/g);
  const tokens=[];
  let at=null;
  for(let i=0;i<parts.length;i++){
    if(i%2){
      const [m,s,ms=""]=parts[i].slice(1,-1).split(/[:.]/);
      at=(+m*60 + +s)*1000 + Number(ms.padEnd(3,"0"))-offset;
      continue;
    }
    for(const match of parts[i].matchAll(/\s+|\S+/gu)){
      const word=match[0];
      if(!word.trim()){
        if(tokens.length) tokens.at(-1).space=" ";
        continue;
      }
      tokens.push({word,at,space:"",weight:Math.sqrt(Array.from(word).length)});
      at=null;
    }
  }
  if(tokens.length) tokens.at(-1).space="";
  return {tokens,end:at};
}

function timeWords(row,next){
  const tokens=row.tokens;
  let start=Math.max(row.at,tokens[0]?.at??row.at);
  for(let i=0;i<tokens.length;){
    // Interpolate only within a gap between known timestamps. Don't stretch
    // an untimed final phrase across a long instrumental outro.
    let j=i+1, weight=tokens[i].weight;
    while(j<tokens.length && !(tokens[j].at!=null && tokens[j].at>start)){
      weight+=tokens[j++].weight;
    }
    const limit=tokens[j]?.at ?? row.end;
    const estimate=Math.max(1200,weight*320);
    const gapEnd=next-start<=estimate*2?next:start+estimate;
    const end=limit!=null && limit>start?Math.min(next,limit):gapEnd;
    const step=Math.max(0,end-start)/weight;
    for(;i<j;i++){
      const token=tokens[i];
      token.start=start;
      start+=token.weight*step;
      token.finish=start;
    }
  }
}

function parseLyrics(text){
  const rows=[];
  const offset=Number(text.match(/\[offset:([+-]?\d+)\]/i)?.[1]||0);
  for(const line of text.split(/\r?\n/)){
    const time=/\[(\d{1,3}):([0-5]\d)(?:[.:](\d{1,3}))?\]/g;
    const content=line.replace(time,"").trim();
    for(const [,m,s,ms] of line.matchAll(time)){
      rows.push({at:(+m*60 + +s)*1000 + Number((ms||"").padEnd(3,"0"))-offset,
        ...splitCue(content,offset)});
    }
  }
  rows.sort((a,b)=>a.at-b.at);
  rows.forEach((row,i)=>timeWords(row,rows[i+1]?.at??Infinity));
  return rows;
}
// Keep the folder snapshot local to this browser and signed-in account.
function lyricFiles(uid, files){
  return new Promise((resolve,reject)=>{
    const request=indexedDB.open("daybreak-lyrics",1);
    request.onupgradeneeded=()=>request.result.createObjectStore("folders");
    request.onerror=()=>reject(request.error);
    request.onsuccess=()=>{
      const db=request.result;
      const tx=db.transaction("folders",files===undefined?"readonly":"readwrite");
      const store=tx.objectStore("folders");
      const op=files===undefined?store.get(uid):files===null?store.delete(uid):store.put(files,uid);
      tx.oncomplete=()=>resolve(op.result);
      tx.onabort=()=>reject(tx.error);
      db.close();
    };
  });
}

function playlistCover(url){
  if(url==="liked"){
    const heart=document.createElement("span");
    heart.className="likedCover";
    heart.setAttribute("aria-hidden","true");
    heart.textContent="\u2665";
    return heart;
  }
  const img=document.createElement("img");
  img.alt="";
  img.loading="lazy";
  img.referrerPolicy="no-referrer";
  img.onerror=()=>{img.onerror=null;img.src="./sunrise.svg"};
  img.src=/^https:\/\/(?:[\w-]+\.)*(?:scdn\.co|spotifycdn\.com|spotifycdn\.net|spotify\.com)\//i.test(url)?url:"./sunrise.svg";
  return img;
}

export function dashboard(api,uid) {
  let lyrics=[], lyricIndex=-2, lyricKey="", library=new Map();
  const picker=$("dayPicker"), choices=$("dayChoices");
  let folder=new Map(), readVersion=0, likedAvailable=false;
  let folderVersion=0, timing=null, folderMatch=false;
  const rail=$("lyricRail"), lines=$("lines");
  let health = {}, player = {}, enabled, plan, applied, dirty=false, busy=false, saving=false;
  let stateReady=false, switchBusy=false, touched=0;
  let queuedVolume=null, pendingVolume=null, volumePointer=null;
  const volume=$("volume"), volumeArea=$("volumeArea");
  let revision=null, conflict=false, playerAt=0, lastCommand="", active=true;
  let switchError="", drag=null, pendingSeek=null, frame=0;
  const seek=$("seek"), seekArea=$("seekArea");
  const online = () => navigator.onLine && !!health.agentOnline && !!health.lastSeenAt &&
    Date.now() - health.lastSeenAt.toMillis() < 40000 && Date.now() - touched < 40000;
  function receipt(text,error=false) {
    lastCommand=text;
    for (const id of ["receipt","healthReceipt"]) show(id,text,error);
  }
  function centerLine(snap=false){
    const focus=rail.children[Math.max(0,lyricIndex)];
    if(!focus || !lines.clientHeight) return;
    const y=lines.clientHeight/2-focus.offsetTop-focus.offsetHeight/2;
    if(snap) rail.classList.add("snap");
    rail.style.transform="translateY("+y+"px)";
    if(snap){
      void rail.offsetHeight;
      rail.classList.remove("snap");
    }
  }
  const resizeLyrics=new ResizeObserver(()=>centerLine(true));
  resizeLyrics.observe(lines);
  resizeLyrics.observe(rail);
  function paintWords(row,value){
    // Drive the fill from the same clock as the scrubber, including pause
    // and backwards seeks. Only the singing word needs a per-frame repaint.
    for(const token of row.tokens){
      const state=value<token.start?"waiting":value>=token.finish?"sung":"singing";
      if(token.state!==state){
        token.state=state;
        token.node.className=state;
      }
      if(state==="singing"){
        const progress=(value-token.start)/(token.finish-token.start);
        token.node.style.setProperty("--fill",(progress*100).toFixed(2)+"%");
      }
    }
  }
  function paintLyrics(value){
    if(!lyrics.length || !$("lyrics").open || lines.hidden) return;
    let low=0,high=lyrics.length;
    while(low<high){
      const middle=(low+high)>>1;
      if(lyrics[middle].at<=value) low=middle+1;
      else high=middle;
    }
    if(low) paintWords(lyrics[low-1],value);
    if(low-1===lyricIndex) return;
    const last=lyricIndex;
    if(last>=0) rail.children[last].removeAttribute("id");
    lyricIndex=low-1;
    if(lyricIndex>=0) rail.children[lyricIndex].id="currentLine";
    centerLine(last===-2 || !!drag || Math.abs(last-lyricIndex)>1);
  }
  function loadLyrics(text,fromFolder=false){
    lyrics=parseLyrics(text);
    folderMatch=fromFolder;
    lyricIndex=-2;
    rail.replaceChildren();
    const nodes=document.createDocumentFragment();
    for(const row of lyrics){
      const button=document.createElement("button");
      if(!row.tokens.length) button.textContent="· · ·";
      for(const token of row.tokens){
        token.node=document.createElement("span");
        token.node.textContent=token.word;
        button.append(token.node);
        if(token.space) button.append(token.space);
      }
      button.dir="auto";
      button.tabIndex=-1;
      button.setAttribute("aria-label","Seek to "+seconds(Math.max(0,row.at))+" · "+button.textContent);
      button.onclick=()=>commitSeek(row.at);
      nodes.append(button);
    }
    rail.append(nodes);
    lines.hidden=!lyrics.length || !!timing;
    $("removeLyrics").hidden=!lyrics.length || fromFolder;
    show("lyricBadge",lyrics.length?"Synced":"");
    show("lyricsInfo",lyrics.length?"Tap a line to jump to it.":lyricKey?
      "No timed lyrics saved for this song. Paste lyrics or import your own files below.":"Choose a song to get started.");
    paintLyrics(seek.valueAsNumber);
  }
  function saveLyrics(text){
    loadLyrics(text);
    $("localLyrics").open=false;
    try{localStorage.setItem(lyricKey,text)}catch{show("lyricsInfo","Storage unavailable. Lyrics loaded for this session only.")}
  }
  function endTiming(){
    timing=null;
    $("timing").hidden=true;
    $("localLyrics").hidden=false;
    lines.hidden=!lyrics.length;
    show("timingLine","");
    show("timingStep","");
    show("lyricBadge",lyrics.length?"Synced":"");
    paintLyrics(seek.valueAsNumber);
  }
  function timingStep(){
    const i=timing.timestamps.length;
    show("timingStep","Line "+(i+1)+" of "+timing.words.length+" · Tap when this line starts.");
    show("timingLine",timing.words[i]);
    $("undoLine").disabled=!i;
    show("markLine",i===timing.words.length-1?"Mark and save":"Mark line now");
  }
  $("startTiming").onclick=()=>{
    const text=$("lyricText").value.trim();
    if(!lyricKey || !text || text.length>65536)
      return show("lyricsInfo","Choose a song and paste up to 65,536 characters.",true);
    ++readVersion;
    if(parseLyrics(text).length){
      saveLyrics(text);
      $("lyricText").value="";
      return;
    }
    timing={words:text.split(/\r?\n/).map(s=>s.trim()).filter(Boolean),timestamps:[]};
    lines.hidden=$("localLyrics").hidden=true;
    $("timing").hidden=false;
    show("lyricsInfo","Start playback at the beginning, then mark each line.");
    show("lyricBadge","Timing");
    timingStep();
  };
  $("undoLine").onclick=()=>{timing.timestamps.pop();timingStep()};
  $("cancelTiming").onclick=()=>{
    endTiming();
    show("lyricsInfo","Timing cancelled.");
    matchFolder(player);
  };
  $("markLine").onclick=()=>{
    if(!timing) return;
    const ms=Math.round(seek.valueAsNumber);
    if(!player.isPlaying || !online() || seek.disabled || drag || pendingSeek)
      return show("lyricsInfo","Wait for playback to start before marking a line.",true);
    if(ms<=(timing.timestamps.at(-1)??-1))
      return show("lyricsInfo","Mark after the previous line or undo it.",true);
    timing.timestamps.push(ms);
    show("lyricsInfo","");
    if(timing.timestamps.length<timing.words.length) return timingStep();
    const text=timing.timestamps.map((t,i)=>"["+seconds(t)+"."+String(t%1000).padStart(3,"0")+"]"+timing.words[i]).join("\n");
    endTiming();
    $("lyricText").value="";
    saveLyrics(text);
  };
  endTiming();
  loadLyrics("");
  const normalize=name=>name.normalize("NFC").trim().toLowerCase().replace(/\s+/g," ");
  async function readLyrics(file,fromFolder=false){
    const key=lyricKey, version=++readVersion;
    if(!key || !file) return;
    if(file.size>262144) return show("lyricsInfo","Choose a file under 256 KB.",true);
    let text;
    try{text=await file.text()}catch{
      if(active && version===readVersion) show("lyricsInfo","Could not read the file.",true);
      return;
    }
    if(!active || key!==lyricKey || version!==readVersion) return;
    if(!parseLyrics(text).length) return show("lyricsInfo","No timed lines found. Use [mm:ss.xx] timestamps.",true);
    if(fromFolder) loadLyrics(text,true);
    else saveLyrics(text);
  }
  function matchFolder(track){
    if(!folder.size || !lyricKey || lyrics.length || timing) return;
    const artists=track.artistNames||"";
    const file=folder.get(track.trackId) || folder.get(normalize(artists+" - "+track.trackName)) ||
      folder.get(normalize(artists.split(", ")[0]+" - "+track.trackName));
    if(file) readLyrics(file,true);
    else show("lyricsInfo","No folder match for this song. You can paste and sync it below.");
  }
  function useFolder(files){
    ++readVersion;
    if(folderMatch) loadLyrics("");
    folder=files;
    $("clearFolder").hidden=!folder.size;
    show("folderInfo",folder.size?Array.from(folder.values()).filter(Boolean).length+" unique timed files.":"");
    matchFolder(player);
  }
  lyricFiles(uid).then(files=>{
    if(active && !folderVersion && files instanceof Map && !timing) useFolder(files);
  }).catch(()=>{if(active) show("folderInfo","Folder storage unavailable. You can still use this session.")});
  $("lyricFolder").onchange=async event=>{
    const files=new Map();
    for(const file of event.target.files){
      if(!/\.lrc$/i.test(file.name) || file.size>262144) continue;
      const stem=file.name.slice(0,-4);
      const key=/^[a-zA-Z0-9]{22}$/.test(stem)?stem:normalize(stem);
      files.set(key,files.has(key)?null:file.slice());
    }
    event.target.value="";
    if(!files.size) return show("folderInfo","No .lrc files under 256 KB found.",true);
    const version=++folderVersion;
    useFolder(files);
    try{await lyricFiles(uid,files)}
    catch{if(active && version===folderVersion) show("folderInfo","Folder available for this session only.",true)}
  };
  $("clearFolder").onclick=async()=>{
    const version=++folderVersion;
    try{
      await lyricFiles(uid,null);
      if(active && version===folderVersion) useFolder(new Map());
    }catch{if(active) show("folderInfo","Cannot clear folder storage.",true)}
  };
  function setTrack(track){
    ++readVersion;
    endTiming();
    $("lyricText").value="";
    const id=track.trackId;
    const valid=/^[a-zA-Z0-9]{22}$/.test(id);
    lyricKey=valid?"daybreak:lrc:"+uid+":"+id:"";
    $("startTiming").disabled=$("lyricFile").disabled=!valid;
    let text="";
    try{if(valid) text=localStorage.getItem(lyricKey)||""}catch{}
    loadLyrics(text);
    matchFolder(track);
  }
  $("lyrics").ontoggle=()=>{
    if($("lyrics").open){
      paintLyrics(seek.valueAsNumber);
      centerLine(true);
    }
  };
  $("lyricFile").onchange=event=>{
    readLyrics(event.target.files[0]);
    event.target.value="";
  };
  $("removeLyrics").onclick=()=>{
    ++readVersion;
    try{localStorage.removeItem(lyricKey)}catch{return show("lyricsInfo","Unable to remove saved lyrics.",true)}
    loadLyrics("");
    matchFolder(player);
  };
  function previewDay(d){
    const input=$("uri-"+d), row=input.parentElement;
    row.querySelector("img,.likedCover")?.remove();
    row.querySelector("small")?.remove();
    const item=library.get(uri(input.value));
    if(!item) return;
    const name=document.createElement("small");
    name.textContent=item.name;
    row.querySelector("label").append(name);
    row.prepend(playlistCover(item.artwork));
  }
  $("closePicker").onclick=()=>picker.close();
  picker.onclick=event=>{
    const r=picker.getBoundingClientRect();
    if(event.target===picker && (event.clientX<r.left || event.clientX>r.right ||
        event.clientY<r.top || event.clientY>r.bottom)) picker.close();
  };
  choices.onkeydown=event=>{
    const i=days.indexOf(event.target.dataset.day);
    const jump={ArrowDown:(i+1)%7,ArrowUp:(i+6)%7,Home:0,End:6}[event.key];
    if(Number.isInteger(jump)){
      event.preventDefault();
      choices.children[jump].focus();
    }
  };
  function pickDay(trigger,key,item){
    if(!plan || saving) return;
    show("pickerPlaylist",item.name);
    choices.replaceChildren();
    for(const d of days){
      const button=document.createElement("button"), time=document.createElement("span");
      const selected=uri($("uri-"+d).value)===key;
      button.dataset.day=d;
      button.textContent=label(d);
      if(selected) button.setAttribute("aria-current","true");
      const clock=$("time-"+d).value;
      time.textContent=$("on-"+d).checked && clock ? shortTime(new Date("2000-01-01T"+clock)) : "Off";
      button.append(time);
      button.onclick=()=>{
        picker.close();
        if(!active || !plan || saving || !library.has(key)) return;
        const input=$("uri-"+d);
        input.value=key;
        input.dispatchEvent(new Event("input",{bubbles:true}));
        show("libraryInfo",label(d)+": "+item.name+". Save week to apply.");
      };
      choices.append(button);
    }
    trigger.setAttribute("aria-expanded","true");
    picker.onclose=()=>trigger.setAttribute("aria-expanded","false");
    picker.showModal();
    const rect=trigger.getBoundingClientRect(), h=picker.offsetHeight;
    const top=rect.bottom+h+20<=innerHeight ? rect.bottom+8 : rect.top-h-8;
    picker.style.setProperty("--y",Math.max(12,Math.min(top,innerHeight-h-12))+"px");
    picker.style.setProperty("--x",Math.max(12,Math.min(rect.left,innerWidth-picker.offsetWidth-12))+"px");
    (choices.querySelector("[aria-current]")||choices.firstChild).focus({preventScroll:true});
  }
  function filterLibrary(){
    const query=normalize($("filterLibrary").value);
    let hits=0;
    for(const card of $("library").children){
      card.hidden=!card.dataset.search.includes(query);
      if(!card.hidden) hits++;
    }
    $("noMatches").hidden=hits!==0;
  }
  $("filterLibrary").oninput=filterLibrary;
  let browser=null;
  const listSongs=$("songList");
  function songControls(ready){
    const choices=player.devices || [];
    if(browser.devices!==JSON.stringify(choices)){
      browser.devices=JSON.stringify(choices);
      $("songDevices").replaceChildren();
      for(const device of choices){
        const button=document.createElement("button");
        button.textContent=device.name;
        button.dataset.target=device.id;
        button.onclick=()=>{
          browser.target=device.id;
          update();
        };
        $("songDevices").append(button);
      }
    }
    if(!choices.some(d=>d.id===browser.target)) browser.target=null;
    const target=browser.target || player.activeDeviceId;
    for(const button of $("songDevices").children){
      button.setAttribute("aria-pressed",String(button.dataset.target===target));
      button.disabled=!ready;
    }
    const name=choices.find(d=>d.id===target)?.name||player.deviceName;
    show("songDevice",target?"Play on "+name:choices.length?"Choose where to play":"Open Spotify on a device, then refresh Devices in Player.");
    const key=[ready,target,player.trackId,player.isPlaying,listSongs.childElementCount].join(":");
    if(browser.controls===key) return;
    browser.controls=key;
    for(const row of listSongs.children){
      row.disabled=!ready || !target || row.hasAttribute("data-unavailable");
      row.setAttribute("aria-current",String(!!player.isPlaying && row.dataset.track===player.trackId));
    }
  }
  function closeSongs(){
    browser=null;
    listSongs.replaceChildren();
    $("songDevices").replaceChildren();
    show("songDevice","");
    $("songs").hidden=true;
    $("collectionGrid").hidden=false;
    $("songQuery").value="";
    $("filterSongs").value="";
    show("songTitle","");
    show("songReceipt","");
    $("sourceLink").removeAttribute("href");
  }
  $("backLibrary").onclick=()=>{
    const trigger=browser.trigger;
    closeSongs();
    (trigger?.isConnected?trigger:$("filterLibrary")).focus();
  };
  $("showPlayer").onclick=()=>{
    playerTab.click();
    if(!player.activeDeviceId) $("devicePicker").open=true;
    $("player").scrollIntoView({block:"start"});
  };
  function showSongCount(){
    const b=browser;
    if(!b) return;
    const unavailable=b.rows.filter(t=>t.available===false).length;
    const progress=b.rows.length+(b.total!=null?" / "+b.total+" songs":" songs")+
      (unavailable?" · "+unavailable+" unavailable":"");
    const query=normalize($("filterSongs").value);
    const prefix=query?b.matches+" matches · ":"";
    show("songInfo",prefix+progress+(b.loading?" · Loading...":b.error?" · "+b.error:""),!!b.error);
    $("moreSongs").hidden=b.loading || b.offset===null;
    $("moreSongs").textContent=b.error?"Retry":"Load more";
  }
  function playFromList(index){
    if(!browser || busy || !online()) return;
    const deviceId=browser.target || player.activeDeviceId;
    const tracks=browser.rows.slice(index).filter(t=>t.available!==false).slice(0,50);
    const button=listSongs.querySelector('[data-index="'+index+'"]');
    if(!deviceId || !button || button.disabled || !tracks.length) return;
    send("play_track",{trackIds:tracks.map(t=>t.id),deviceId});
  }
  function renderSongs(reset=false){
    const b=browser;
    if(!b) return;
    if(reset){
      b.controls=null;
      b.matches=0;
      b.rendered=0;
      listSongs.replaceChildren();
      listSongs.scrollTop=0;
    }
    const query=normalize($("filterSongs").value);
    const batch=document.createDocumentFragment();
    for(;b.rendered<b.rows.length;b.rendered++){
      const index=b.rendered, song=b.rows[index];
      if(!normalize(song.name+" "+song.artists).includes(query)) continue;
      b.matches++;
      const button=document.createElement("button"), meta=document.createElement("span");
      const title=document.createElement("b"),artist=document.createElement("small"),time=document.createElement("time");
      title.textContent=song.name;
      artist.textContent=song.artists;
      meta.append(title,artist);
      time.textContent=song.available===false?"Unavailable":seconds(song.duration);
      if(song.available===false) button.dataset.unavailable="";
      button.dataset.index=index;
      button.dataset.track=song.id;
      button.setAttribute("aria-label","Play "+song.name+" by "+song.artists);
      button.title=song.name+" · "+song.artists;
      button.onclick=()=>playFromList(index);
      button.append(playlistCover(song.artwork),meta,time);
      batch.append(button);
    }
    listSongs.append(batch);
    showSongCount();
    update();
  }
  $("filterSongs").oninput=()=>renderSongs(true);
  async function loadSongs(){
    const b=browser;
    if(!b || b.loading || b.offset===null) return;
    b.loading=true;
    b.error="";
    showSongCount();
    try{
      // Show the first page immediately; keep playback available while the rest loads.
      do{
        if(!online()) throw Error("Laptop offline. Reconnect and retry.");
        const result=await api.send(b.action,{...b.args,offset:b.offset},health,()=>{});
        if(!active || browser!==b) return;
        if(result.status!=="success" || !result.page) throw Error(result.message||"Cannot load songs.");
        const {tracks,total,nextOffset}=result.page;
        b.rows.push(...tracks);
        b.total=total;
        b.offset=Number.isInteger(nextOffset) && nextOffset>b.offset ? nextOffset : null;
        renderSongs();
      }while(b.offset!==null && b.action==="browse_tracks" && !$("playlists").hidden);
    }catch(e){
      b.error=e.message;
    }finally{
      b.loading=false;
      if(active && browser===b) showSongCount();
    }
  }
  $("moreSongs").onclick=loadSongs;
  function openSongs(title,args,trigger=null){
    browser={action:args.query?"search_tracks":"browse_tracks",args,trigger,offset:0,
      rows:[],matches:0,rendered:0,loading:false,error:""};
    listSongs.replaceChildren();
    listSongs.scrollTop=0;
    $("songs").hidden=false;
    $("collectionGrid").hidden=true;
    $("filterSongs").value="";
    $("filterSongs").hidden=!!args.query;
    $("sourceLink").hidden=!args.source;
    if(args.source) $("sourceLink").href=args.source==="liked"?likedUrl:"https://open.spotify.com/playlist/"+args.source;
    show("songTitle",title);
    show("songReceipt","");
    $("backLibrary").focus({preventScroll:true});
    $("songSearch").scrollIntoView({block:"start"});
    update();
    loadSongs();
  }
  $("songSearch").onsubmit=event=>{
    event.preventDefault();
    const query=$("songQuery").value.trim();
    if(query && online()) openSongs("Results for “"+query+"”",{query});
  };
  function renderLibrary(data){
    const list=$("library");
    list.replaceChildren();
    library=new Map();
    const liked={name:"Liked Songs",artwork:"liked"};
    likedAvailable=data.libraryConnected===true && data.likedCount>0;
    $("connectLibrary").hidden=data.libraryConnected===true;
    for(const item of [liked,...(data.playlists||[])]){
      if(item!==liked && !/^[a-zA-Z0-9]{22}$/.test(item.id)) continue;
      const key=item===liked?likedUri:"spotify:playlist:"+item.id;
      library.set(key,item);
      const card=document.createElement("article"),link=document.createElement("button");
      card.dataset.search=normalize(item.name);
      link.className="browse";
      link.setAttribute("aria-label","Browse "+item.name);
      link.onclick=()=>openSongs(item.name,{source:item===liked?"liked":item.id},link);
      link.append(playlistCover(item.artwork),item.name);
      if(item===liked && data.libraryConnected) link.append(" ("+data.likedCount+")");
      const trigger=document.createElement("button");
      if(item===liked && !likedAvailable){
        trigger.textContent=data.libraryConnected?"No songs":"Connect library";
        trigger.disabled=!!data.libraryConnected;
        trigger.onclick=()=>{
          $("connectLibrary").open=true;
          $("connectLibrary").querySelector("summary").focus();
        };
      }else{
        trigger.className="assignDay";
        trigger.textContent="Use on...";
        trigger.setAttribute("aria-label","Assign "+item.name+" to a day");
        trigger.setAttribute("aria-haspopup","dialog");
        trigger.setAttribute("aria-controls","dayPicker");
        trigger.setAttribute("aria-expanded","false");
        trigger.onclick=()=>pickDay(trigger,key,item);
      }
      card.append(link,trigger);
      list.append(card);
    }
    show("libraryInfo",data.message||"Waiting for the laptop to sync your playlists.");
    filterLibrary();
    for(const d of days) previewDay(d);
    update();
  }
  function paintSeek(position){
    const value=Math.max(0,Math.min(player.durationMs||0,Math.round(position)));
    if(seek.valueAsNumber!==value) seek.value=value;
    seek.style.setProperty("--progress",100*value/(player.durationMs||1)+"%");
    const elapsed=seconds(value);
    paintLyrics(value);
    if($("elapsed").textContent!==elapsed) {
      show("elapsed",elapsed);
      seek.setAttribute("aria-valuetext",elapsed+" of "+seconds(player.durationMs||0));
    }
  }
  function drawProgress(){
    if(!active || drag || $("player").hidden) return;
    const now=Date.now();
    const playing=player.isPlaying && online() && now-playerAt<45000;
    const position=pendingSeek?.position ?? player.progressMs ?? 0;
    const since=pendingSeek?.at ?? playerAt;
    const progress=position+(playing ? Math.max(0,now-since) : 0);
    paintSeek(progress);
    if(!frame && playing && progress<player.durationMs){
      frame=requestAnimationFrame(()=>{frame=0;drawProgress()});
    }
  }
  function renderDevices(){
    const choices=player.devices || [];
    const list=$("deviceList");
    const focused=list.contains(document.activeElement) ? document.activeElement.dataset.deviceId : null;
    list.replaceChildren();
    for(const device of choices){
      const current=device.id===player.activeDeviceId;
      const button=document.createElement("button");
      const label=document.createElement("span"), type=document.createElement("small");
      label.textContent=device.name;
      type.textContent=device.type;
      label.append(type);
      button.dataset.deviceId=device.id;
      button.setAttribute("aria-current",String(current));
      button.append(label,current?"Active":"Switch");
      button.disabled=true;
      button.onclick=()=>send("transfer",{deviceId:device.id});
      list.append(button);
    }
    show("deviceHint",player.deviceError || (choices.length>1
      ? "Choose a device to move playback. Alarms stay on the laptop."
      : "Open Spotify on another device with the same account, then tap Refresh."));
    update();
    if(focused) Array.from(list.children).find(b=>b.dataset.deviceId===focused)?.focus({preventScroll:true});
  }
  function nextAlarm() {
    if (!stateReady || enabled === false || !plan) {
      show("nextTime",enabled === false ? "Off" : "Checking...");
      show("nextDay",enabled === false ? "Scheduled playback is paused." : "Waiting for the laptop schedule.");
      return;
    }
    const clock = new Date();
    const offset = health.localTime?.match(/([+-])(\d\d):(\d\d)$/);
    const zone = offset ? (offset[1] === "-" ? -1 : 1) * (+offset[2]*60 + +offset[3]) : -clock.getTimezoneOffset();
    const local = new Date(clock.getTime()+zone*60000);
    for(let n=0;n<8;n++) {
      const d=days[(local.getUTCDay()+6+n)%7], row=plan.days[d];
      const [h,m]=row.time.split(":").map(Number);
      if(!row.enabled || (!n && h*60+m<=local.getUTCHours()*60+local.getUTCMinutes())) continue;
      show("nextTime",shortTime(new Date(2000,0,1,h,m)));
      show("nextDay",(n===0?"Today":n===1?"Tomorrow":label(d))+" / Laptop time");
      return;
    }
    show("nextTime","No alarms");
    show("nextDay","Enable a day in Alarms.");
  }
  function update() {
    const up=online(), connected=up && player.spotifyApiReady &&
      player.session===health.session && !!playerAt && Date.now()-playerAt<45000;
    const ready=connected && !busy;
    const device=!!player.activeDeviceId;
    $("findSong").disabled=!up;
    if(browser) songControls(ready);
    show("online",up ? "Agent online" : "Agent offline");
    $("online").classList.toggle("good",up);
    $("toggle").disabled=!stateReady || switchBusy || !navigator.onLine;
    $("toggle").setAttribute("aria-checked",String(!!enabled));
    show("toggle",enabled ? "Schedule on":"Schedule off");
    for (const btn of document.querySelectorAll("[data-action]")) {
      const action=btn.dataset.action;
      btn.disabled=!ready || (!["play_today","check","refresh_devices","refresh_library"].includes(action) && !device);
    }
    for(const button of $("deviceList").children)
      button.disabled=!ready || button.dataset.deviceId===player.activeDeviceId;
    volume.disabled=!connected || (busy && busy!=="set_volume") || !device || !Number.isInteger(player.volumePercent);
    if(volume.disabled && (volumePointer!==null || queuedVolume!==null)) resetVolume();
    seek.disabled=!ready || !device || !player.durationMs || !player.trackId;
    if(seek.disabled && drag) cancelDrag();
    $("save").disabled=!dirty || saving || conflict || !navigator.onLine || !plan;
    $("reset").disabled=!plan || saving;
    $("library").inert=!plan || saving;
    let warning = switchError || health.scheduleError || "";
    if(!warning && plan && !samePlan(plan,applied)) warning="Saved in Firebase. Waiting for Windows to confirm wake timers.";
    if(!warning && !up) warning="Laptop offline. Playback controls need an awake laptop. Schedule changes sync when it reconnects.";
    if(!warning && player.lastError) warning=player.lastError;
    if(!warning && !ready && !busy) warning="Waiting for fresh Spotify status from the laptop.";
    show("notice",warning);
    $("notice").hidden=!warning;
    if(!lastCommand) show("receipt",up && ready ? "Ready to play." : "Waiting for Spotify.");
    nextAlarm();
    drawProgress();
  }
  function fill() {
    if(!plan) return;
    for(const d of days) {
      const row=plan.days[d];
      $("time-"+d).value=row.time;
      $("on-"+d).checked=row.enabled;
      $("uri-"+d).value=row.playlist;
      $("uri-"+d).oninput();
      previewDay(d);
    }
    $("fallback").checked=plan.fallback;
    $("late").value=plan.lateMinutes;
    dirty=conflict=false;
    update();
  }
  $("planner").oninput=event=>{
    if(event.target.closest("#collectionGrid,#songSearch,#songs")) return;
    if(event.target.id.startsWith("uri-")) previewDay(event.target.id.slice(4));
    dirty=true;
    show("saved",conflict?"Schedule changed elsewhere. Discard edits to reload.":"Unsaved changes.",conflict);
    update();
  };
  $("reset").onclick=()=>{fill();show("saved","Edits discarded.")};
  $("save").onclick=async()=>{
    const next={days:{},lateMinutes:Number($("late").value),fallback:$("fallback").checked};
    for(const d of days) {
      const playlist=uri($("uri-"+d).value), time=$("time-"+d).value;
      if(playlist===likedUri && !likedAvailable && plan.days[d].playlist!==likedUri)
        return show("saved","Connect a library with liked songs first.",true);
      if(!playlist || !time) return show("saved","Check "+label(d)+" in "+(!time?"Alarms.":"Playlists."),true);
      next.days[d]={enabled:$("on-"+d).checked,time,playlist};
    }
    saving=true;
    const fields=$("planner").querySelectorAll("input,select");
    fields.forEach(el=>el.disabled=true);
    update();
    try {
      await api.save(next,revision);
      dirty=conflict=false;
      plan=next;
      fill();
      show("saved","Saved. Check the status above for laptop confirmation.");
    } catch(e){show("saved",e.message,true)}
    finally{saving=false;fields.forEach(el=>el.disabled=false);update()}
  };
  $("toggle").onclick=async()=>{
    switchError="";switchBusy=true;update();
    try {await api.toggle(!enabled)}
    catch(e) { switchError=e.message; }
    finally{switchBusy=false;update()}
  };
  async function send(action, payload={}) {
    if(!online() || busy) return;
    const origin=browser;
    const picking=["transfer","refresh_devices"].includes(action);
    const report=(text,error=false)=>{
      receipt(text,error);
      if(picking)show("deviceReceipt",text,error);
      if(action==="play_track" && browser && origin===browser) show("songReceipt",text,error);
    };
    busy=action;
    if(action!=="set_volume") report("Sending to laptop...");
    update();
    try {
      const result=await api.send(action,payload,health,action==="set_volume"?()=>{}:report);
      if(!active) return;
      if(action==="refresh_library") show("libraryInfo",result.message,result.status!=="success");
      if(action!=="set_volume" || queuedVolume===null) report(result.message,result.status!=="success");
      if(action==="seek" && pendingSeek){
        if(result.status==="success"){
          pendingSeek.confirmedAt=result.updatedAt?.toMillis() ?? Date.now();
          if(playerAt>=pendingSeek.confirmedAt) pendingSeek=null;
        }else pendingSeek=null;
      }
      if(action==="set_volume" && pendingVolume){
        if(result.status==="success"){
          pendingVolume.confirmedAt=result.updatedAt?.toMillis() ?? Date.now();
          if(playerAt>=pendingVolume.confirmedAt) pendingVolume=null;
        }else resetVolume();
      }
    }catch(e){
      if(action==="seek") pendingSeek=null;
      if(action==="set_volume") resetVolume();
      if(action==="refresh_library") show("libraryInfo",e.message,true);
      if(active) report(e.message,true);
    }
    finally{
      busy=false;
      if(active){
        update();
        if(queuedVolume!==null) flushVolume();
      }
    }
  }
  for(const btn of document.querySelectorAll("[data-action]")) btn.onclick=()=>{
    const action=btn.dataset.action;
    if(action==="play_today" && !confirm("Play today's playlist on the laptop at 100% Spotify volume?")) return;
    if(action==="refresh_library") show("libraryInfo","Refreshing Spotify playlists...");
    send(action);
  };
  function paintVolume(value){
    volume.value=value??0;
    volume.style.setProperty("--progress",volume.value+"%");
    show("level",value==null?"N/A":volume.value+"%");
  }
  function resetVolume(){
    queuedVolume=pendingVolume=null;
    if(volumePointer!==null && volumeArea.hasPointerCapture(volumePointer))
      volumeArea.releasePointerCapture(volumePointer);
    volumePointer=null;
    paintVolume(player.volumePercent);
  }
  // One in flight, one latest value. Never replay intermediate slider positions.
  function flushVolume(){
    if(busy || queuedVolume===null) return;
    if(volume.disabled || !online()) return resetVolume();
    const value=queuedVolume;
    queuedVolume=null;
    pendingVolume={value};
    send("set_volume",{volumePercent:value,deviceId:player.activeDeviceId});
  }
  function changeVolume(value){
    if(volume.disabled || !online()) return;
    paintVolume(value);
    queuedVolume=value===(pendingVolume?.value??player.volumePercent)?null:value;
    flushVolume();
  }
  function volumeAt(event){
    const rect=volume.getBoundingClientRect();
    const thumb=parseFloat(getComputedStyle(volume).getPropertyValue("--thumb")) || 0;
    const ratio=(event.clientX-rect.left-thumb/2)/Math.max(1,rect.width-thumb);
    changeVolume(Math.round(Math.min(1,Math.max(0,ratio))*100));
  }
  volumeArea.onpointerdown=event=>{
    if(volume.disabled || !event.isPrimary || event.button!==0 || volumePointer!==null) return;
    event.preventDefault();
    volumePointer=event.pointerId;
    volumeArea.setPointerCapture(volumePointer);
    volumeAt(event);
  };
  volumeArea.onpointermove=event=>{if(volumePointer===event.pointerId) volumeAt(event)};
  volumeArea.onpointerup=event=>{
    if(volumePointer!==event.pointerId) return;
    volumeAt(event);
    volumePointer=null;
  };
  volumeArea.onlostpointercapture=volumeArea.onpointercancel=event=>{
    if(volumePointer===event.pointerId) volumePointer=null;
  };
  volume.oninput=()=>changeVolume(volume.valueAsNumber);
  function commitSeek(position){
    if(seek.disabled || busy || !online()) return drawProgress();
    const positionMs=Math.max(0,Math.min(Math.round(position),player.durationMs-1));
    // Keep the chosen position until the agent reports a post-command snapshot.
    pendingSeek={position:positionMs,at:Date.now()};
    send("seek",{positionMs,trackId:player.trackId});
  }
  function cancelDrag(){
    if(!drag) return;
    const id=drag.id;
    drag=null;
    if(seekArea.hasPointerCapture(id)) seekArea.releasePointerCapture(id);
    drawProgress();
  }
  function preview(event){
    const fraction=(event.clientX-drag.left)/drag.width;
    paintSeek(fraction*player.durationMs);
  }
  // Capture on the wrapper: native touch changes must not also submit a seek.
  seekArea.onpointerdown=event=>{
    if(seek.disabled || !event.isPrimary || event.button!==0 || drag) return;
    event.preventDefault();
    const rect=seek.getBoundingClientRect();
    const thumb=parseFloat(getComputedStyle(seek).getPropertyValue("--thumb")) || 0;
    drag={id:event.pointerId,left:rect.left+thumb/2,width:Math.max(1,rect.width-thumb)};
    seekArea.setPointerCapture(event.pointerId);
    preview(event);
  };
  seekArea.onpointermove=event=>{if(drag?.id===event.pointerId) preview(event)};
  seekArea.onpointerup=event=>{
    if(drag?.id!==event.pointerId) return;
    preview(event);
    drag=null;
    commitSeek(seek.valueAsNumber);
  };
  seekArea.onpointercancel=seekArea.onlostpointercapture=event=>{
    if(drag?.id===event.pointerId) cancelDrag();
  };
  seek.onkeydown=event=>{
    const steps={ArrowLeft:-5000,ArrowDown:-5000,ArrowRight:5000,ArrowUp:5000};
    if(Object.hasOwn(steps,event.key) && !drag){
      event.preventDefault();
      commitSeek(seek.valueAsNumber+steps[event.key]);
    }
  };
  // Preserve native keyboard and assistive-technology changes.
  seek.onchange=()=>{if(!drag) commitSeek(seek.valueAsNumber)};
  const playerTab=document.querySelector('[data-tab="player"]');
  playerTab.addEventListener("click",drawProgress);
  const timer=setInterval(update,1000);
  update();
  function details(){
    const fields=[
      ["Computer",health.computer || "Waiting"],["Last contact",health.lastSeenAt?shortTime(health.lastSeenAt.toDate()):"Unknown"],
      ["Battery",health.battery==null?"Unknown":health.battery+"%"+(health.pluggedIn?" / Plugged in":" / Unplugged")],
      ["Spotify",player.spotifyApiReady?"Authorized":"Unavailable"],
      ["Desktop",player.spotifyRunning?"Running":"Closed"],
      ["Wake timers",samePlan(plan,applied) && !health.scheduleError?"Synced":"Pending"]
    ];
    $("details").replaceChildren();
    for(const [k,v] of fields){
      const dt=document.createElement("dt"),dd=document.createElement("dd");
      dt.textContent=k; dd.textContent=v;
      $("details").append(dt,dd);
    }
  }
  return {
    stop(){
      active=false;
      resetVolume();
      $("library").replaceChildren();
      closeSongs();
      picker.close();
      choices.replaceChildren();
      show("pickerPlaylist","");
      $("filterLibrary").value="";
      folder.clear();
      resizeLyrics.disconnect();
      lyricKey="";
      endTiming();
      $("lyricText").value="";
      $("clearFolder").hidden=true;
      $("startTiming").disabled=$("lyricFile").disabled=true;
      show("folderInfo","");
      loadLyrics("");
      playerTab.removeEventListener("click",drawProgress);
      clearInterval(timer);
      cancelAnimationFrame(frame);
      cancelDrag();
    },
    library:renderLibrary,
    control(value){enabled=value;stateReady=true;update()},
    schedule(data){
      const next=data || applied;
      if(dirty && !saving && !samePlan(next,plan)){
        conflict=true;show("saved","Schedule changed elsewhere. Discard edits to reload.",true);
      }
      revision=data?.updatedAt ?? null;
      plan=next;
      if(!dirty) fill();
      details();
      update();
    },
    status(data){
      health=data;
      if(health.lastSeenAt) touched=Date.now();
      applied=data.scheduleApplied;
      if(!plan && applied){plan=applied;fill()}
      details();
      update();
    },
    player(data){
      if(player.trackId!==data.trackId) setTrack(data);
      const changed=data.activeDeviceId!==player.activeDeviceId;
      const newPlayback=changed || data.trackId!==player.trackId || data.session!==player.session;
      if(newPlayback) cancelDrag();
      const redraw=changed || data.deviceError!==player.deviceError ||
        JSON.stringify(data.devices)!==JSON.stringify(player.devices);
      if(changed || data.session!==player.session) {
        resetVolume();
        if(!busy) show("deviceReceipt","");
      }
      player=data;
      details();
      playerAt=data.updatedAt?.toMillis()||Date.now();
      if(newPlayback || playerAt>=pendingSeek?.confirmedAt) pendingSeek=null;
      show("device",data.activeDeviceId ? data.deviceName : "Choose a device");
      if(redraw) renderDevices();
      show("track",data.trackName||"Nothing playing");
      show("artist",data.artistNames||"");
      $("art").src=/^https:\/\/i\.scdn\.co\/image\/[0-9a-z]+$/i.test(data.artwork)?data.artwork:"./sunrise.svg";
      $("play").dataset.action=data.isPlaying?"pause":"resume";
      $("play").setAttribute("aria-label",data.isPlaying?"Pause":"Play");
      $("playIcon").setAttribute("d",data.isPlaying?"M5 4h5v16H5zm9 0h5v16h-5z":"M6 3v18l15-9z");
      if(playerAt>=pendingVolume?.confirmedAt) pendingVolume=null;
      if(!pendingVolume && queuedVolume===null && volumePointer===null) paintVolume(data.volumePercent);
      seek.max=data.durationMs||1;
      seek.setAttribute("aria-valuetext",seconds(seek.valueAsNumber)+" of "+seconds(data.durationMs||0));
      show("duration",seconds(data.durationMs||0));
      update();
    },
    history(rows){
      $("history").replaceChildren();
      if(!rows.length) show("history","Waiting for the first run.");
      for(const row of rows){
        const entry=document.createElement("article");
        const title=document.createElement("b"), body=document.createElement("p");
        title.textContent=row.status+" / "+row.at.toDate().toLocaleString();
        body.textContent=row.message;
        entry.append(title,body);
        $("history").append(entry);
      }
    }
  };
}
