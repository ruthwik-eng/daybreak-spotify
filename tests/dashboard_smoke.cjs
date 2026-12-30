// Exercise the staged browser modules with an isolated emulator, never the real Firebase app.
const {chromium}=require("playwright");
const {initializeTestEnvironment}=require("@firebase/rules-unit-testing");
const {doc,setDoc,collection,getDocs,serverTimestamp,Timestamp}=require("firebase/firestore");
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const root=path.join(__dirname,"..");
const id="demo-spotify", origin="http://127.0.0.1:18791";
const email="owner@example.test";
const mime={".html":"text/html",".js":"text/javascript",".svg":"image/svg+xml",".css":"text/css",
  ".png":"image/png",".webmanifest":"application/manifest+json"};
async function routePage(route){
  const url=new URL(route.request().url());
  const name=path.basename(url.pathname)||"index.html";
  if(url.origin===origin && (url.pathname.startsWith("/google.firestore.") || url.pathname.startsWith("/v1/")))
    return route.continue();
  if(url.origin===origin){
    if(url.pathname.startsWith("/identitytoolkit.googleapis.com/") || url.pathname.startsWith("/securetoken.googleapis.com/")){
      const response=await route.fetch({url:"http://127.0.0.1:9099"+url.pathname+url.search});
      if(!response.ok())console.log(url.pathname,response.status(),(await response.json()).error?.message?.split(":")[0]);
      return route.fulfill({response});
    }
    if(name==="firebase-config.json")return route.fulfill({json:{projectId:id,apiKey:"demo",appId:"demo"}});
    if(!mime[path.extname(name)])return route.abort();
    if(name.startsWith("icon-"))return route.fulfill({status:204});
    return route.fulfill({path:path.join(root,"dashboard",name),contentType:mime[path.extname(name)]});
  }
  if(url.origin!=="https://www.gstatic.com")return route.abort();
  const serve=body=>route.fulfill({body,contentType:"text/javascript",headers:{"Access-Control-Allow-Origin":"*"}});
  if(name==="firebase-auth.js")return serve(
    'export * from "./auth-real.js"; import * as a from "./auth-real.js";'+
    'export function getAuth(app){const auth=a.getAuth(app);'+
    'a.connectAuthEmulator(auth,"'+origin+'",{disableWarnings:true});return auth}'+
    'const google=()=>a.GoogleAuthProvider.credential(JSON.stringify({sub:"owner",email:"'+email+'",email_verified:true}));'+
    'export function signInWithPopup(auth){return a.signInWithCredential(auth,google())}'+
    'export function reauthenticateWithPopup(user){return a.reauthenticateWithCredential(user,google())}');
  if(name==="firebase-firestore.js")return serve(
    'export * from "./firestore-real.js"; import * as f from "./firestore-real.js";'+
    'export function getFirestore(app){const db=f.getFirestore(app);'+
    'f.connectFirestoreEmulator(db,"127.0.0.1",18791);return db}');
  const sdk=name==="firestore-real.js"?"firebase-firestore.js":name==="auth-real.js"?"firebase-auth.js":name;
  return serve(fs.readFileSync(path.join(process.env.NODE_PATH,"firebase",sdk),"utf8"));
}
async function test(){
  assert.equal(process.env.FIRESTORE_EMULATOR_HOST,"127.0.0.1:18791");
  assert.equal(process.env.FIREBASE_AUTH_EMULATOR_HOST,"127.0.0.1:9099");
  const env=await initializeTestEnvironment({projectId:id,firestore:{host:"127.0.0.1",port:18791}});
  const browser=await chromium.launch({channel:"chrome",headless:true});
  const errors=[];
  try{
    await env.withSecurityRulesDisabled(async ctx=>{
      const db=ctx.firestore();
      const health=doc(db,"automation/agentHealth");
      const status=doc(db,"automation/playerStatus");
      const beat=async()=>setDoc(health,{agentOnline:true,session:"browser",lastSeenAt:serverTimestamp(),
        computer:"TEST-LAPTOP",battery:84,pluggedIn:true,localTime:new Date().toISOString()});
      await beat();
      await setDoc(doc(db,"automation/library"),{playlists:[
        {name:"Sample playlist",id:"b".repeat(22),artwork:"https://i.scdn.co/image/test"},
        {name:"No cover",id:"d".repeat(22),artwork:""}],message:"2 playlists from Spotify."});
      await setDoc(status,{session:"browser",updatedAt:serverTimestamp(),spotifyApiReady:true,
        spotifyRunning:true,deviceName:"Test laptop",activeDeviceId:"pc",
        devices:[{name:"Test laptop",type:"Computer",id:"pc"},{name:"Test phone",type:"Smartphone",id:"phone"}],
        trackName:"Morning devotional",artistNames:"Test artist",
        volumePercent:45,durationMs:240000,progressMs:5000,isPlaying:true,trackId:"a".repeat(22)});
      await setDoc(doc(db,"alarmHistory/demo"),{status:"playing",at:serverTimestamp(),message:"Test alarm."});
      const page=await browser.newPage({serviceWorkers:"block",hasTouch:true});
      page.setDefaultTimeout(9000);
      page.on("pageerror",e=>errors.push(e.message));
      page.on("console",m=>{if(m.type()==="error" && !m.text().startsWith("Failed to load resource"))console.log(m.text().slice(0,150))});
      await page.route("**/*",routePage);
      await page.route("https://i.scdn.co/image/test",route=>route.fulfill({
        contentType:"image/svg+xml",body:'<svg xmlns="http://www.w3.org/2000/svg" width="60" height="60"/>'}));
      await page.goto(origin+"/");
      const text=sel=>page.locator(sel).innerText();
      const click=sel=>page.locator(sel).click();
      const tab=t=>click('[data-tab="'+t+'"]');
      const wait=async(sel,value)=>page.locator(sel).filter({hasText:value}).waitFor();
      const fill=(sel,value)=>page.locator(sel).fill(value);
      const password=crypto.randomUUID();
      await page.setViewportSize({width:390,height:844});
      await click("#login");
      await click("#passwordSetup summary");
      await fill("#newPassword",password);
      await fill("#confirmPassword",password+"a");
      await click("#linkPassword");
      await wait("#setupStatus","Passwords do not match");
      await fill("#confirmPassword",password);
      await click("#linkPassword");
      await wait("#setupStatus","Password saved").catch(async e=>{
        console.log("Setup status:",await text("#setupStatus"),"Browser errors:",errors);
        throw e;
      });
      assert.equal(await page.inputValue("#newPassword"),"");
      await Promise.all([page.waitForEvent("load"),click("#logout")]);
      await click("#emailOption");
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),"email form overflow");
      await fill("#email",email);
      await fill("#password",password+"a");
      await click("#emailLogin");
      await wait("#authMessage","Unable to sign in");
      assert.equal(await page.inputValue("#password"),"");
      assert(await page.locator("#app").isHidden());
      await click("#forgot");
      await wait("#authMessage","reset link");
      const actions=await (await fetch("http://127.0.0.1:9099/emulator/v1/projects/demo-spotify/oobCodes")).json();
      assert(actions.oobCodes.some(row=>row.email===email && row.requestType==="PASSWORD_RESET"));
      await fill("#password",password);
      await click("#emailLogin");
      await wait("#online","Agent online");
      assert(await page.locator("#passwordSetup").isHidden());
      const accounts=await (await fetch("http://127.0.0.1:9099/identitytoolkit.googleapis.com/v1/projects/demo-spotify/accounts:batchGet",
        {headers:{Authorization:"Bearer owner"}})).json();
      assert.equal(accounts.users.length,1);
      assert.deepEqual(accounts.users[0].providerUserInfo.map(p=>p.providerId).sort(),["google.com","password"]);
      console.log("Auth emulator: owner access, password linking, invalid password, recovery and email login passed.");
      await wait("#receipt","Ready to play");
      if(await text("#toggle")==="Schedule off")await click("#toggle");
      await wait("#toggle","Schedule on");
      await page.locator("#nextTime").filter({hasNotText:"Checking"}).waitFor();
      for(const width of [390,1280]){
        await page.setViewportSize({width,height:850});
        for(const name of ["player","schedule","playlists","health"]){
          await tab(name);
          assert(await page.locator("#"+name).isVisible());
          assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),name+" overflow");
          if(name==="player")await page.screenshot({path:path.join(root,".alarm-state","preview-"+width+".png"),fullPage:true});
        }
      }
      await wait("#history","Test alarm.");
      await wait("#details","Authorized");
      await tab("schedule");
      await page.locator("#time-friday").fill("06:12");
      await click("#on-monday");
      await tab("playlists");
      await wait("#library","Sample playlist");
      assert.equal(await page.locator("#library img").first().getAttribute("src"),"https://i.scdn.co/image/test");
      await click("#library article:first-child button:last-child");
      assert(await page.locator("#connectLibrary").evaluate(el=>el.open));
      await setDoc(doc(db,"automation/library"),{libraryConnected:true,likedCount:123},{merge:true});
      await wait("#library","Liked Songs (123)");
      await page.setViewportSize({width:390,height:844});
      async function receive(action){
        for(let i=0;i<60;i++){
          const req=(await getDocs(collection(db,"commands"))).docs.find(d=>
            d.data().session==="browser" && d.data().status==="sent" && d.data().action===action);
          if(req) return req;
          await page.waitForTimeout(60);
        }
        throw Error("No command: "+action+"; "+await text("#songInfo"));
      }
      const song=(letter,name,available=true)=>({id:letter.repeat(22),name,available,
        artists:"Sample artist",duration:214000,artwork:"https://i.scdn.co/image/test"});
      const answer=(req,tracks,nextOffset=null)=>setDoc(req.ref,{status:"success",message:"Loaded",
        page:{tracks,nextOffset,total:4}},{merge:true});
      await page.getByRole("button",{name:"Browse Sample playlist"}).click();
      const first=await receive("browse_tracks");
      assert.equal(first.data().source,"b".repeat(22));
      await answer(first,[song("a","First song"),song("b","Chosen track")],2);
      const second=await receive("browse_tracks");
      assert.equal(second.data().offset,2);
      await answer(second,[song("c","Unavailable song",false),song("d","Last song")]);
      await wait("#songInfo","4 / 4");
      assert(await page.locator("#songList button").nth(2).isDisabled());
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),"song list overflow");
      await page.locator("#songs").screenshot({path:path.join(root,".alarm-state","songs.png")});
      await fill("#filterSongs","chosen");
      assert.equal(await page.locator("#songList button").count(),1);
      await click('#songDevices [data-target="phone"]');
      await page.locator("#songList button").tap();
      const play=await receive("play_track");
      assert.equal(play.data().deviceId,"phone");
      assert.deepEqual(play.data().trackIds,["b".repeat(22),"d".repeat(22)]);
      await setDoc(play.ref,{status:"success",message:"Requested"},{merge:true});
      await wait("#songReceipt","Requested");
      await click("#backLibrary");
      await page.getByRole("button",{name:"Browse Liked Songs"}).click();
      const liked=await receive("browse_tracks");
      assert.equal(liked.data().source,"liked");
      await fill("#songQuery","artist");
      await click("#findSong");
      const search=await receive("search_tracks");
      assert.equal(search.data().query,"artist");
      await answer(search,[song("z","Search result")]);
      await answer(liked,[song("a","Stale result")]);
      await wait("#songList","Search result");
      assert.equal(await page.locator("#songList button").count(),1);
      assert.equal(page.context().pages().length,1);
      await click("#backLibrary");
      await beat();
      console.log("In-app browsing, track search, filtering, paging and targeted playback passed.");
      await fill("#filterLibrary","sample");
      assert.equal(await page.locator("#library article:visible").count(),1);
      await fill("#filterLibrary","");
      assert.equal(await page.locator("#library select").count(),0);
      const assign=page.getByRole("button",{name:"Assign Sample playlist to a day"});
      for(const width of [390,1280]){
        await page.setViewportSize({width,height:740});
        await assign.click();
        assert.equal(await page.locator("#dayChoices button").count(),7);
        assert(await page.locator("#dayPicker").evaluate(el=>{
          const r=el.getBoundingClientRect();
          return r.left>=0 && r.top>=0 && r.right<=innerWidth && r.bottom<=innerHeight;
        }));
        await page.locator("#dayPicker").screenshot({path:path.join(root,".alarm-state","picker-"+width+".png")});
        await page.keyboard.press("End");
        assert.equal(await page.evaluate(()=>document.activeElement.dataset.day),"sunday");
        await page.keyboard.press("Escape");
        assert(await page.locator("#dayPicker").isHidden());
        assert.notEqual(await page.inputValue("#uri-monday"),"spotify:playlist:"+"b".repeat(22));
      }
      await page.getByRole("button",{name:"Assign Liked Songs to a day"}).click();
      await click("#dayChoices [data-day=tuesday]");
      assert.equal(await page.inputValue("#uri-tuesday"),"spotify:collection:tracks");
      assert.equal(await page.locator("#link-tuesday").getAttribute("href"),"https://open.spotify.com/collection/tracks");
      await assign.click();
      await page.locator("#dayChoices [data-day=monday]").tap();
      await wait("#uris small","Sample playlist");
      assert.equal(await page.inputValue("#uri-monday"),"spotify:playlist:"+"b".repeat(22));
      await page.locator("#uri-monday").fill("invalid");
      await click("#save");
      await wait("#saved","Check Monday");
      await page.locator("#uri-monday").fill("https://open.spotify.com/playlist/"+"b".repeat(22)+"?foo");
      assert.equal(await page.locator("#save").evaluate(el=>getComputedStyle(el).webkitTapHighlightColor),"rgba(0, 0, 0, 0)");
      await page.locator("#save").tap();
      await wait("#saved","Saved.");
      const schedule=(await require("firebase/firestore").getDoc(doc(db,"automation/schedule"))).data();
      assert.equal(schedule.days.friday.time,"06:12");
      assert.equal(schedule.days.monday.enabled,false);
      assert.equal(schedule.days.monday.playlist,"spotify:playlist:"+"b".repeat(22));
      assert.equal(schedule.days.tuesday.playlist,"spotify:collection:tracks");
      await fill("#filterLibrary","Sample");
      await fill("#songQuery","another search");
      assert(await page.locator("#save").isDisabled(),"browsing must not edit the schedule");
      await beat();
      await tab("player");
      await page.setViewportSize({width:390,height:844});
      await click("#lyrics > summary");
      assert.equal(await page.locator("#lyrics a").count(),0);
      await wait("#lyricsInfo","No timed lyrics");
      await click("#localLyrics summary");
      await fill("#lyricText","First cue\nSecond cue");
      await click("#startTiming");
      await wait("#timingLine","First cue");
      await click("#markLine");
      await wait("#timingLine","Second cue");
      await click("#undoLine");
      await wait("#timingLine","First cue");
      await click("#markLine");
      await page.waitForTimeout(150);
      await click("#markLine");
      await wait("#currentLine","Second cue");
      await click("#localLyrics summary");
      await click("#removeLyrics");
      await page.evaluate(()=>{
        const batch=new DataTransfer();
        batch.items.add(new File(["[00:00.00]Folder test"],"Test artist - Morning devotional.lrc"));
        batch.items.add(new File(["[00:00.00]Ignore non-LRC"],"Test artist - New track.txt"));
        const input=document.getElementById("lyricFolder");
        input.files=batch.files;
        input.dispatchEvent(new Event("change"));
      });
      await wait("#currentLine","Folder test");
      await wait("#folderInfo","1 unique");
      await page.locator("#lyricFile").setInputFiles({name:"timing.lrc",mimeType:"text/plain",
        buffer:Buffer.from("[00:00.00]Test A\n[01:00.50]<01:00.50>Test B <01:02.00>highlighting <01:03.00>across two lines<01:05.00>\n[02:00.00]Test C")});
      await wait("#currentLine","Test A");
      await page.waitForTimeout(600);
      assert(await page.locator("#currentLine").evaluate(el=>{
        const r=el.getBoundingClientRect(),v=document.getElementById("lines").getBoundingClientRect();
        return Math.abs(r.y+r.height/2-v.y-v.height/2)<3;
      }),"active line centered");
      assert.notEqual(await page.locator("#lyricRail").evaluate(el=>getComputedStyle(el).transitionDuration),"0s");
      await page.emulateMedia({reducedMotion:"reduce"});
      assert.equal(await page.locator("#lyricRail").evaluate(el=>getComputedStyle(el).transitionDuration),"0s");
      await page.emulateMedia({reducedMotion:"no-preference"});
      await setDoc(status,{isPlaying:false,progressMs:62500,updatedAt:serverTimestamp()},{merge:true});
      await wait("#currentLine","Test B");
      await page.waitForTimeout(650);
      const activeWord=page.locator("#currentLine .singing");
      const fillPercent=()=>activeWord.evaluate(el=>parseFloat(el.style.getPropertyValue("--fill")));
      assert.equal(await activeWord.textContent(),"highlighting");
      assert.equal(await fillPercent(),50);
      assert.equal(await page.locator("#currentLine .sung").count(),2);
      assert.equal(await page.locator("#currentLine .waiting").count(),3);
      assert(!((await text("#currentLine")).includes("<01:")));
      assert(await activeWord.evaluate(el=>getComputedStyle(el).backgroundImage.includes("linear-gradient")));
      await page.locator("#lyrics").screenshot({path:path.join(root,".alarm-state","lyrics-mobile.png")});
      assert.equal(await fillPercent(),50,"paused fill must not drift");
      await setDoc(status,{progressMs:62250,updatedAt:serverTimestamp()},{merge:true});
      await page.waitForFunction(()=>document.querySelector("#currentLine .singing")?.style.getPropertyValue("--fill")==="25.00%");
      await setDoc(status,{progressMs:300,updatedAt:serverTimestamp()},{merge:true});
      await wait("#currentLine","Test A");
      assert.equal(await activeWord.textContent(),"Test","line-only timestamps interpolate word fill");
      assert.equal(await page.locator("#currentLine .waiting").textContent(),"A");
      console.log("Word highlighting, pause, rewind and line-only timing passed.");
      await setDoc(status,{isPlaying:true,progressMs:5000,updatedAt:serverTimestamp()},{merge:true});
      await wait("#currentLine","Test A");
      await beat();
      const slider=page.locator("#seek");
      await slider.evaluate(el=>el.scrollIntoView({block:"center"}));
      const box=await slider.boundingBox();
      const touch=await page.context().newCDPSession(page);
      const finger=(type,x,y=0)=>touch.send("Input.dispatchTouchEvent",{
        type,touchPoints:x==null?[]:[{x:box.x+box.width*x,y:box.y+box.height/2+y}]
      });
      const value=async()=>Number(await slider.inputValue());
      const seeks=async()=>(await getDocs(collection(db,"commands"))).docs.filter(
        d=>d.data().session==="browser" && d.data().action==="seek");
      assert(box.height>=44);
      const before=await value();
      await page.waitForTimeout(180);
      assert((await value())>before,"playback progress should advance between one-second ticks");
      await finger("touchStart",.12);
      await finger("touchMove",.5,32);
      await page.waitForFunction(()=>document.getElementById("seek").valueAsNumber>115000);
      assert(Math.abs(await value()-120000)<2000,"drag outside track");
      await finger("touchCancel");
      assert((await value())<60000,"cancel should restore original position");
      await finger("touchStart",.15);
      for(const fraction of [.3,.5,.72]){
        await finger("touchMove",fraction);
        await page.waitForFunction(x=>Math.abs(document.getElementById("seek").valueAsNumber/240000-x)<.04,fraction);
      }
      assert.equal((await seeks()).length,0,"no intermediate commands");
      await wait("#currentLine","Test C");
      await finger("touchEnd");
      await wait("#receipt","Sent.");
      const sent=await seeks();
      assert.equal(sent.length,1);
      const target=sent[0].data().positionMs;
      assert(Math.abs(target/240000-.72)<.04);
      await setDoc(status,{progressMs:8000,updatedAt:serverTimestamp()},{merge:true});
      await page.waitForTimeout(1100);
      assert((await value())>=target,"stale snapshot reset the thumb");
      await setDoc(sent[0].ref,{status:"success",message:"Seek confirmed",updatedAt:serverTimestamp()},{merge:true});
      await wait("#receipt","Seek confirmed");
      assert((await value())>=target);
      await setDoc(status,{progressMs:target+1000,updatedAt:serverTimestamp()},{merge:true});
      await finger("touchStart",.25);
      await setDoc(status,{trackId:"c".repeat(22),trackName:"New track",progressMs:0,updatedAt:serverTimestamp()},{merge:true});
      await wait("#track","New track");
      assert(await page.locator("#lines").isHidden());
      await finger("touchEnd");
      await page.waitForTimeout(250);
      assert(await slider.isEnabled(),"cancel must not start a second seek");
      assert.equal((await seeks()).length,1,"changed track must cancel drag");
      await setDoc(status,{trackId:"a".repeat(22),trackName:"Morning devotional",updatedAt:serverTimestamp()},{merge:true});
      await wait("#track","Morning devotional");
      await wait("#currentLine","Test A");
      await click("#localLyrics summary");
      await click("#removeLyrics");
      await wait("#currentLine","Folder test");
      await click("#lyrics > summary");
      const area=page.locator("#volumeArea");
      await area.evaluate(el=>el.scrollIntoView({block:"center"}));
      const v=await area.boundingBox();
      const slide=(type,f)=>touch.send("Input.dispatchTouchEvent",{type,
        touchPoints:f==null?[]:[{x:v.x+9+f*(v.width-18),y:v.y+v.height/2}]});
      const volumeRequests=async()=>(await getDocs(collection(db,"commands"))).docs.filter(
        d=>d.data().session==="browser" && d.data().action==="set_volume");
      async function volumeRequest(n){
        for(let i=0;i<40;i++){
          const rows=await volumeRequests();
          if(rows.length===n)return rows.find(row=>row.data().status==="sent");
          await page.waitForTimeout(80);
        }
        throw Error("Volume command count should be "+n);
      }
      await slide("touchStart",.25);
      const initial=await volumeRequest(1);
      assert.equal(initial.data().deviceId,"pc");
      for(const level of [.4,.55,.8])await slide("touchMove",level);
      await wait("#level","80%");
      await slide("touchEnd");
      assert.equal((await volumeRequests()).length,1);
      await setDoc(initial.ref,{status:"success",updatedAt:serverTimestamp(),message:"First"},{merge:true});
      const last=await volumeRequest(2);
      assert.equal(last.data().volumePercent,80);
      await setDoc(last.ref,{status:"success",updatedAt:serverTimestamp(),message:"Final"},{merge:true});
      await wait("#receipt","Final");
      await setDoc(status,{volumePercent:80,updatedAt:serverTimestamp()},{merge:true});
      await wait("#level","80%");
      console.log("Playlist assignment, cover art, local timed lyrics and live volume passed.");
      await beat();
      console.log("Touch preview, release, stale status, cancellation, track change and tap highlights passed.");
      await click("#devicePicker summary");
      assert(await page.locator('[data-device-id="pc"]').isDisabled());
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),"device picker overflow");
      await page.screenshot({path:path.join(root,".alarm-state","devices.png"),fullPage:true});
      for(const action of ["refresh_devices","transfer","next","seek","pause","previous","check"]){
        if(action==="transfer")await click('[data-device-id="phone"]');
        else if(action==="seek")await page.locator("#seek").press("ArrowRight");
        else{
          if(action==="check")await tab("health");
          await click('[data-action="'+action+'"]');
        }
        const message=action==="check"?"#healthReceipt":"#receipt";
        await wait(message,"Sent.");
        const requests=(await getDocs(collection(db,"commands"))).docs.filter(
          d=>d.data().session==="browser" && d.data().status==="sent");
        assert.equal(requests.length,1);
        const req=requests[0];
        assert.equal(req.data().action,action);
        if(action==="seek")assert.equal(req.data().trackId,"a".repeat(22));
        if(action==="transfer"){
          assert.equal(req.data().deviceId,"phone");
          assert(await page.locator('[data-device-id="phone"]').isDisabled());
          await setDoc(status,{deviceName:"Test phone",activeDeviceId:"phone",updatedAt:serverTimestamp()},{merge:true});
          await wait("#device","Test phone");
          assert(await page.locator('[data-device-id="phone"]').getAttribute("aria-current")==="true");
        }
        await setDoc(req.ref,{status:"success",message:"Confirmed "+action},{merge:true});
        await wait(message,"Confirmed "+action);
      }
      await beat();
      await page.reload();
      await wait("#online","Agent online");
      await tab("player");
      await click("#lyrics > summary");
      await wait("#currentLine","Folder test");
      await click("#localLyrics summary");
      await click("#clearFolder");
      await wait("#lyricsInfo","No timed lyrics");
      assert(await page.locator("#lines").isHidden());
      console.log("In-app line timing, centered motion, reduced motion, folder restore and clearing passed.");
      await setDoc(health,{lastSeenAt:Timestamp.fromMillis(1)},{merge:true});
      await wait("#online","Agent offline");
      assert(await page.locator("[data-action=next]").isDisabled());
      assert(await page.locator('[data-device-id="pc"]').isDisabled());
      assert.deepEqual(errors,[]);
      console.log("Dashboard emulator: desktop, mobile, alarms, playlists, history, receipts and offline lock passed.");
    });
  }finally{await browser.close();await env.cleanup()}
}
test().catch(e=>{console.error(e);process.exitCode=1});
