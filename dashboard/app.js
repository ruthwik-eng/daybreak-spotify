import { initializeApp } from "https://www.gstatic.com/firebasejs/13.4.0/firebase-app.js";
import { getAuth, GoogleAuthProvider, onAuthStateChanged, signInWithPopup, signOut,
  signInWithEmailAndPassword, sendPasswordResetEmail, EmailAuthProvider,
  reauthenticateWithPopup, updatePassword, linkWithCredential }
  from "https://www.gstatic.com/firebasejs/13.4.0/firebase-auth.js";
import { getFirestore, collection, doc, onSnapshot, orderBy, query, limit,
  serverTimestamp, setDoc, deleteDoc, runTransaction }
  from "https://www.gstatic.com/firebasejs/13.4.0/firebase-firestore.js";
import { dashboard } from "./ui.js";

const $ = id => document.getElementById(id);
let installPrompt;
window.addEventListener("beforeinstallprompt", event => {
  event.preventDefault();
  installPrompt=event;
  $("install").hidden=false;
});
$("install").onclick=async()=>{
  await installPrompt.prompt();
  $("install").hidden=true;
};
const service = "serviceWorker" in navigator ? navigator.serviceWorker.register("./sw.js").catch(()=>null) : null;
const subscriptions = [];
function reset() {
  for (const stop of subscriptions.splice(0)) stop();
  $("password").value="";
  $("setupForm").reset();
  $("setupEmail").value="";
  $("passwordSetup").open=false;
  $("passwordSetup").hidden=true;
  $("setupStatus").hidden=true;
  $("app").hidden=true;
  $("welcome").hidden=false;
  $("logout").hidden=true;
}
function fail(error) {
  const messages={
    "auth/popup-closed-by-user":"Sign-in cancelled. Try again when ready.",
    "auth/popup-blocked":"Allow pop-ups for this site and try again.",
    "auth/too-many-requests":"Too many attempts. Try again later.",
    "auth/network-request-failed":"Check your connection and try again.",
    "auth/invalid-email":"Enter a valid email address.",
    "permission-denied":"This account does not have dashboard access. Sign out and use the authorized account."
  };
  $("authMessage").textContent=messages[error.code] || "Unable to sign in. Check your details or try Google.";
}
function configureSignIn(auth) {
  const form=$("emailForm"), email=$("email"), password=$("password");
  const message=$("authMessage");
  const busy=value=>{
    for(const el of $("signInOptions").querySelectorAll("button,input")) el.disabled=value;
  };
  busy(false);
  $("emailOption").onclick=()=>{
    form.hidden=!form.hidden;
    $("emailOption").setAttribute("aria-expanded",String(!form.hidden));
    $("emailOption").textContent=form.hidden?"Sign in with email":"Hide email sign-in";
    password.value="";
    message.textContent="";
    if(!form.hidden) email.focus();
  };
  $("login").onclick=async()=>{
    busy(true);
    password.value="";
    try{await signInWithPopup(auth,new GoogleAuthProvider())}
    catch(error){fail(error)}
    finally{busy(false)}
  };
  form.onsubmit=async event=>{
    event.preventDefault();
    busy(true);
    message.textContent="Signing in...";
    try{await signInWithEmailAndPassword(auth,email.value.trim(),password.value)}
    catch(error){fail(error)}
    finally{password.value="";busy(false)}
  };
  $("forgot").onclick=async()=>{
    if(!email.reportValidity()) return;
    busy(true);
    password.value="";
    message.textContent="Requesting a reset link...";
    try{
      await sendPasswordResetEmail(auth,email.value.trim());
      message.textContent="If this address has an account, check your inbox and spam folder for a reset link.";
    }catch(error){fail(error)}
    finally{busy(false)}
  };
}

// Only offer first-time setup after Firestore has confirmed owner access.
function configurePasswordSetup(auth,user) {
  const providers=user.providerData.map(p=>p.providerId);
  if(!user.emailVerified || !providers.includes("google.com") || providers.includes("password")) return;
  const panel=$("passwordSetup"), form=$("setupForm"), status=$("setupStatus");
  panel.hidden=false;
  $("setupEmail").value=user.email;
  panel.ontoggle=()=>{if(!panel.open) form.reset()};
  form.onsubmit=async event=>{
    event.preventDefault();
    const password=$("newPassword").value;
    status.hidden=false;
    if(password!==$("confirmPassword").value){
      status.textContent="Passwords do not match. Enter the same password twice.";
      return;
    }
    $("linkPassword").disabled=true;
    status.textContent="Confirm your Google account in the pop-up.";
    try{
      const provider=new GoogleAuthProvider();
      provider.setCustomParameters({login_hint:user.email});
      await reauthenticateWithPopup(user,provider);
      if(auth.currentUser?.uid!==user.uid || !panel.open) {
        status.hidden=true;
        return;
      }
      await user.reload();
      if(user.providerData.some(p=>p.providerId==="password")){
        panel.hidden=true;
        status.textContent="Email sign-in is already set up. Use Forgot password to reset it.";
        return;
      }
      if(!user.emailVerified || auth.currentUser?.uid!==user.uid) throw Error("Account changed.");
      try{
        await updatePassword(user,password);
      }catch(error){
        // Some Firebase projects require an explicit credential link for a first password.
        if(error.code!=="auth/operation-not-allowed") throw error;
        await linkWithCredential(user,EmailAuthProvider.credential(user.email,password));
      }
      panel.hidden=true;
      status.textContent="Password saved. You can now sign in with email or Google.";
    }catch(error){
      status.textContent=error.code==="auth/provider-already-linked"
        ? "A password is already linked. Use Forgot password on the sign-in page."
        : "Could not set a password. Allow pop-ups, confirm the same Google account and try again.";
    }finally{
      form.reset();
      $("linkPassword").disabled=false;
    }
  };
}

async function start(){
  const res=await fetch("./firebase-config.json",{cache:"no-store"});
  if(!res.ok) throw Error("Dashboard configuration is unavailable.");
  const config=await res.json();
  const app=initializeApp(config),auth=getAuth(app),db=getFirestore(app);
  const setting=key=>doc(db,"automation",key);
  const control=setting("control"), schedule=setting("schedule");
  configureSignIn(auth);
  $("logout").onclick=()=>signOut(auth).then(()=>location.reload()).catch(fail);
  let generation=0;
  onAuthStateChanged(auth,user=>{
    reset();
    const token=++generation;
    $("signInOptions").hidden=!!user;
    if(!user){$("authMessage").textContent="Use your authorized account.";return}
    $("logout").hidden=false;
    $("account").textContent=user.email;
    $("authMessage").textContent="Checking access...";
    function denied(error){
      if(token!==generation)return;
      generation++;
      reset();
      $("logout").hidden=false;
      fail(error);
    }
    const unsubscribe=onSnapshot(control,{includeMetadataChanges:true},snap=>{
      if(token!==generation || snap.metadata.hasPendingWrites || snap.metadata.fromCache)return;
      if(!$("app").hidden){view.control(snap.data()?.enabled??true);return}
      $("app").hidden=false;
      $("welcome").hidden=true;
      configurePasswordSetup(auth,user);
      const api={
        toggle:enabled=>setDoc(control,{enabled,updatedBy:user.email,updatedAt:serverTimestamp()}),
        save:(plan,revision)=>runTransaction(db,async tx=>{
          const old=(await tx.get(schedule)).data()?.updatedAt;
          if(old ? !revision || !old.isEqual(revision) : !!revision)
            throw Error("Someone edited the schedule. Discard edits and reload.");
          tx.set(schedule,{...plan,updatedAt:serverTimestamp()});
        }),
        send:(action,args,health,report)=>new Promise((resolve,reject)=>{
          const ref=doc(db,"commands",crypto.randomUUID());
          let done=false,stop=()=>{};
          const finish=(result,error)=>{
            if(done)return;
            done=true;clearTimeout(timeout);stop();
            cancels.delete(cancel);
            if(result && ["browse_tracks","search_tracks"].includes(action))
              deleteDoc(ref).catch(()=>{});
            if(error) reject(error); else resolve(result);
          };
          const timeout=setTimeout(()=>finish(null,Error("No confirmation. Check Health before retrying.")),
            action==="play_today"?180000:50000);
          const cancel=()=>finish(null,Error("Signed out."));
          cancels.add(cancel);
          setDoc(ref,{action,...args,session:health.session,seenAt:health.lastSeenAt,
            requestedAt:serverTimestamp(),status:"sent"}).then(()=>{
              if(done)return;
              report("Sent. Waiting for laptop...");
              stop=onSnapshot(ref,row=>{
                const data=row.data();
                if(!data)return;
                if(["success","error","expired"].includes(data.status))finish(data);
                else if(data.message)report(data.message);
              },error=>finish(null,error));
            }).catch(e=>finish(null,e));
        })
      };
      view=dashboard(api,user.uid);
      subscriptions.push(()=>view.stop(),()=>{for(const cancel of cancels) cancel()});
      view.control(snap.data()?.enabled??true);
      for(const [name,update] of [["agentHealth",view.status],["playerStatus",view.player],["schedule",view.schedule],["library",view.library]]){
        subscriptions.push(onSnapshot(setting(name),{includeMetadataChanges:true},row=>{
          if(row.metadata.hasPendingWrites || row.metadata.fromCache || token!==generation)return;
          update(row.data() ?? (name==="schedule"?null:{}));
        },denied));
      }
      subscriptions.push(onSnapshot(query(collection(db,"alarmHistory"),orderBy("at","desc"),limit(7)),
        rows=>view.history(rows.docs.map(d=>d.data())),denied));
      configureAlerts(app,db,config).catch(e=>{$("alertInfo").textContent=e.message});
    },denied);
    const cancels=new Set();
    let view;
    subscriptions.push(unsubscribe);
  },fail);
}
async function configureAlerts(app,db,config){
  const button=$("alerts"), info=$("alertInfo");
  button.disabled=true;
  if(!config.vapidKey || !service || !(await service)){
    info.textContent="Phone alerts require a Web Push public key and HTTPS. Windows alerts still work.";
    return;
  }
  const messaging=await import("https://www.gstatic.com/firebasejs/13.4.0/firebase-messaging.js");
  if(!await messaging.isSupported()){info.textContent="Push is unavailable in this browser.";return}
  const client=messaging.getMessaging(app);
  subscriptions.push(messaging.onMessage(client,payload=>{
    info.textContent=payload.notification?.body || "Check alarm history.";
  }));
  function render(){
    button.textContent=localStorage.alertId?"Disable failure alerts":"Enable failure alerts";
    info.textContent="On this device for Spotify sign-in and alarm failures. Requires a connected laptop.";
    button.disabled=false;
  }
  button.onclick=async()=>{
    button.disabled=true;
    try{
      if(localStorage.alertId){
        await deleteDoc(doc(db,"notifications",localStorage.alertId));
        await messaging.deleteToken(client);
        localStorage.removeItem("alertId");
      }else{
        if(await Notification.requestPermission()!=="granted")throw Error("Allow notifications in your browser first.");
        const token=await messaging.getToken(client,{vapidKey:config.vapidKey,serviceWorkerRegistration:await navigator.serviceWorker.ready});
        const id=crypto.randomUUID();
        await setDoc(doc(db,"notifications",id),{token});
        localStorage.alertId=id;
      }
      render();
    }catch(e){info.textContent=e.message;button.disabled=false}
  };
  render();
}
start().catch(fail);
