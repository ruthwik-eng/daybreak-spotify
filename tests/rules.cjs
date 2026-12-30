// Run with test_emulator.ps1; never connect these tests to production.
const {initializeTestEnvironment,assertFails,assertSucceeds} = require('@firebase/rules-unit-testing');
const {doc,setDoc,getDoc,updateDoc,serverTimestamp,Timestamp,setLogLevel} = require('firebase/firestore');
const fs = require('node:fs');
const path = require('node:path');
const root = path.join(__dirname,'..');
async function main(){
  if(process.env.FIRESTORE_EMULATOR_HOST !== '127.0.0.1:18791') throw Error('Local emulator required');
  setLogLevel('silent');
  const email = 'owner@example.test';
  const rules = fs.readFileSync(path.join(root,'firestore.rules'),'utf8')
    .replace(/email == '[^']+'/, "email == '"+email+"'");
  const env = await initializeTestEnvironment({projectId:'demo-spotify',firestore:{rules, host:'127.0.0.1',port:18791}});
  const owner = env.authenticatedContext('owner',{email,email_verified:true}).firestore();
  const other = env.authenticatedContext('other',{email:'other@example.test',email_verified:true}).firestore();
  const anon = env.unauthenticatedContext().firestore();
  const now = serverTimestamp;
  try{
    const health = 'automation/agentHealth';
    await env.withSecurityRulesDisabled(async ctx=>setDoc(doc(ctx.firestore(),health),
      {session:'session',agentOnline:true,lastSeenAt:now()}));
    const seenAt = (await getDoc(doc(owner,health))).data().lastSeenAt;
    const command = {status:'sent',requestedAt:now(),action:'next',session:'session',seenAt};
    const id = 'commands/'+crypto.randomUUID();
    const req = doc(owner,id);
    await assertFails(getDoc(doc(anon,health)));
    await assertFails(getDoc(doc(other,health)));
    await assertFails(getDoc(doc(other,'automation/library')));
    await assertSucceeds(getDoc(doc(owner,'automation/library')));
    await assertFails(setDoc(doc(owner,'automation/library'),{playlists:[]}));
    const volume={...command,action:'set_volume',volumePercent:0,deviceId:'phone'};
    await assertFails(setDoc(req,{...volume,deviceId:''}));
    await assertFails(setDoc(req,{...volume,volumePercent:101}));
    await assertSucceeds(setDoc(doc(owner,'commands/'+crypto.randomUUID()),volume));
    await assertSucceeds(setDoc(doc(owner,'commands/'+crypto.randomUUID()),{...command,action:'refresh_library'}));
    await assertFails(setDoc(doc(other,id),command));
    const browse={...command,action:"browse_tracks",source:"liked",offset:650};
    const search={...command,action:"search_tracks",query:"Artist",offset:0};
    const play={...command,action:"play_track",trackIds:["t".repeat(22)],deviceId:"pc"};
    for(const c of [browse,search,play]){
      await assertFails(setDoc(doc(other,id),c));
      await assertSucceeds(setDoc(doc(owner,'commands/'+crypto.randomUUID()),c));
    }
    for(const c of [{...browse,source:"external"},{...browse,offset:-1},{...search,query:""},
        {...play,deviceId:""},{...play,trackIds:[]},{...play,trackIds:["bad"]},{...play,volumePercent:80}])
      await assertFails(setDoc(req,c));
    await assertFails(setDoc(doc(owner,health),{agentOnline:true}));
    await assertFails(setDoc(req,{...command, action:'set_volume',volumePercent:101}));
    await assertFails(setDoc(req,{...command, requestedAt:Timestamp.fromMillis(100)}));
    await assertFails(setDoc(req,{...command, seenAt:Timestamp.fromMillis(100)}));
    await assertFails(setDoc(req,{...command, action:'shell'}));
    const transfer={...command,action:'transfer',deviceId:'phone'};
    await assertFails(setDoc(doc(other,id),transfer));
    await assertFails(setDoc(req,{...transfer,deviceId:''}));
    await assertFails(setDoc(req,{...transfer,deviceId:42}));
    await assertFails(setDoc(req,{...transfer,deviceId:'a'.repeat(257)}));
    await assertFails(setDoc(req,{...transfer,volumePercent:100}));
    await assertFails(setDoc(req,{...transfer,session:'old'}));
    await assertFails(setDoc(req,{...transfer,action:'next'}));
    await assertSucceeds(setDoc(doc(owner,'commands/'+crypto.randomUUID()),transfer));
    await assertSucceeds(setDoc(doc(owner,'commands/'+crypto.randomUUID()),{...command,action:'refresh_devices'}));
    await assertSucceeds(setDoc(req,command));
    await assertFails(updateDoc(req,{status:'success'}));
    await assertFails(setDoc(req,command));
    await assertSucceeds(setDoc(doc(owner,'commands/'+crypto.randomUUID()),
      {...command,action:'seek',trackId:'a'.repeat(22),positionMs:6000}));
    const plan = {fallback:true,lateMinutes:5,days:{}};
    for(const day of Object.keys(JSON.parse(fs.readFileSync(path.join(root,'playlists.json.example'),'utf8'))))
      plan.days[day]={enabled:true,time:"07:00",playlist:"spotify:playlist:"+"a".repeat(22)};
    const schedule=doc(owner,'automation/schedule');
    await assertSucceeds(setDoc(schedule,{...plan,updatedAt:now()}));
    await assertFails(updateDoc(schedule,{'days.monday.time':'25:00',updatedAt:now()}));
    await assertFails(updateDoc(schedule,{'days.sunday.playlist':'bad',updatedAt:now()}));
    await assertFails(updateDoc(schedule,{'days.sunday.playlist':'spotify:collection:albums',updatedAt:now()}));
    await assertSucceeds(updateDoc(schedule,{'days.sunday.playlist':'spotify:collection:tracks',updatedAt:now()}));
    await assertSucceeds(setDoc(schedule,{...plan,updatedAt:now()}));
    await assertFails(setDoc(doc(other,'automation/control'),{enabled:true,updatedAt:now(),updatedBy:email}));
    await assertSucceeds(setDoc(doc(owner,'automation/control'),{enabled:false,updatedAt:now(),updatedBy:email}));
    console.log('Firestore emulator: access, timestamp, replay, schedule and control checks passed.');
  }finally{await env.cleanup();}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
