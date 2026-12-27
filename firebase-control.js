import { initializeApp } from "https://www.gstatic.com/firebasejs/13.4.0/firebase-app.js";
import {
  getAuth,
  GoogleAuthProvider,
  onAuthStateChanged,
  signInWithPopup,
  signOut,
} from "https://www.gstatic.com/firebasejs/13.4.0/firebase-auth.js";
import {
  doc,
  getFirestore,
  onSnapshot,
  serverTimestamp,
  setDoc,
} from "https://www.gstatic.com/firebasejs/13.4.0/firebase-firestore.js";

const message = document.getElementById("remote-control-message");
const stateLabel = document.getElementById("remote-control-state");
const signInButton = document.getElementById("firebase-sign-in");
const signOutButton = document.getElementById("firebase-sign-out");
const toggleButton = document.getElementById("automation-toggle");
const userLabel = document.getElementById("firebase-user");

const agentState = document.getElementById("remote-agent-state");
const playerDevice = document.getElementById("remote-player-device");
const playerTrack = document.getElementById("remote-player-track");
const playerArtist = document.getElementById("remote-player-artist");
const playerMessage = document.getElementById("remote-player-message");
const playTodayButton = document.getElementById("remote-play-today");
const previousButton = document.getElementById("remote-previous");
const togglePlaybackButton = document.getElementById("remote-toggle-playback");
const nextButton = document.getElementById("remote-next");
const volumeSlider = document.getElementById("remote-volume-slider");
const volumeValue = document.getElementById("remote-volume-value");
const setVolumeButton = document.getElementById("remote-set-volume");

function showError(error) {
  console.error("Firebase schedule control:", error);
  message.textContent = error.message || "Firebase control could not be loaded.";
  message.classList.add("remote-error");
}

function showPlayerError(text) {
  playerMessage.textContent = text;
  playerMessage.classList.add("remote-error");
}

async function startControl() {
  const response = await fetch("./firebase-config.json", { cache: "no-store" });
  if (!response.ok) {
    throw new Error("Firebase web config is missing. Follow the Firebase setup in README.md.");
  }

  const config = await response.json();
  if (!config.apiKey || !config.authDomain || !config.projectId || !config.appId
      || config.apiKey.startsWith("paste-") || config.projectId.startsWith("your-")) {
    throw new Error("Complete firebase-config.json with the Firebase web app settings first.");
  }

  const app = initializeApp(config);
  const auth = getAuth(app);
  const db = getFirestore(app);
  const controlRef = doc(db, "automation", "control");
  const remoteRef = doc(db, "automation", "remote");
  let controlUnsubscribe = null;
  let remoteUnsubscribe = null;
  let signedInUser = null;
  let enabled = true;
  let controlStateReady = false;
  let writeInProgress = false;
  let agentOnline = false;
  let spotifyApiReady = false;
  let hasDevice = false;
  let isPlaying = false;
  let pendingRequestId = null;

  function updatePlayerButtons() {
    const canSend = Boolean(signedInUser && agentOnline && spotifyApiReady && !pendingRequestId);
    playTodayButton.disabled = !canSend;
    togglePlaybackButton.disabled = !canSend;
    previousButton.disabled = !canSend || !hasDevice;
    nextButton.disabled = !canSend || !hasDevice;
    volumeSlider.disabled = !canSend || !hasDevice;
    setVolumeButton.disabled = !canSend || !hasDevice;
    togglePlaybackButton.textContent = isPlaying ? "Pause" : "Play";
  }

  signInButton.addEventListener("click", async () => {
    try {
      await signInWithPopup(auth, new GoogleAuthProvider());
    } catch (error) {
      showError(error);
    }
  });

  signOutButton.addEventListener("click", () => signOut(auth).catch(showError));

  toggleButton.addEventListener("click", async () => {
    if (!signedInUser || !controlStateReady || writeInProgress) return;
    writeInProgress = true;
    toggleButton.disabled = true;
    const nextState = !enabled;
    message.textContent = "Updating the schedule switch...";
    message.classList.remove("remote-error");
    try {
      await setDoc(controlRef, {
        enabled: nextState,
        updatedAt: serverTimestamp(),
        updatedBy: signedInUser.email,
      }, { merge: true });
    } catch (error) {
      showError(error);
    } finally {
      writeInProgress = false;
      toggleButton.disabled = false;
    }
  });

  async function sendCommand(action, extra = {}) {
    if (!signedInUser || !agentOnline || !spotifyApiReady || pendingRequestId) return;
    const requestId = crypto.randomUUID();
    pendingRequestId = requestId;
    playerMessage.textContent = "Sending command to your laptop...";
    playerMessage.classList.remove("remote-error");
    updatePlayerButtons();

    try {
      await setDoc(remoteRef, {
        requestId,
        action,
        ...extra,
        requestedAt: serverTimestamp(),
        requestedBy: signedInUser.email,
      }, { merge: true });
      playerMessage.textContent = "Command sent. Waiting for the laptop agent...";
      window.setTimeout(() => {
        if (pendingRequestId === requestId) {
          pendingRequestId = null;
          showPlayerError("No confirmation arrived. Check that the laptop is awake and the remote agent is running.");
          updatePlayerButtons();
        }
      }, 60000);
    } catch (error) {
      pendingRequestId = null;
      showPlayerError(error.message || "Could not send the Spotify command.");
      updatePlayerButtons();
    }
  }

  playTodayButton.addEventListener("click", () => sendCommand("play_today"));
  previousButton.addEventListener("click", () => sendCommand("previous"));
  togglePlaybackButton.addEventListener("click", () => sendCommand("toggle_playback"));
  nextButton.addEventListener("click", () => sendCommand("next"));
  volumeSlider.addEventListener("input", () => {
    volumeValue.textContent = `${volumeSlider.value}%`;
  });
  setVolumeButton.addEventListener("click", () => sendCommand("set_volume", {
    volumePercent: Number.parseInt(volumeSlider.value, 10),
  }));

  onAuthStateChanged(auth, (user) => {
    signedInUser = user;
    controlStateReady = false;
    pendingRequestId = null;
    if (controlUnsubscribe) controlUnsubscribe();
    if (remoteUnsubscribe) remoteUnsubscribe();
    controlUnsubscribe = null;
    remoteUnsubscribe = null;

    const signedIn = Boolean(user);
    signInButton.hidden = signedIn;
    signOutButton.hidden = !signedIn;
    toggleButton.disabled = !signedIn;
    userLabel.textContent = signedIn ? `Signed in as ${user.email}` : "Not signed in";

    if (!signedIn) {
      stateLabel.textContent = "Sign in required";
      stateLabel.classList.remove("remote-off");
      toggleButton.textContent = "Sign in to control schedule";
      message.textContent = "Only the Google account allowed by Firestore rules can change this switch.";
      message.classList.remove("remote-error");
      agentOnline = false;
      spotifyApiReady = false;
      playerDevice.textContent = "Sign in to view laptop status.";
      playerMessage.textContent = "Sign in with the authorized Google account to use player controls.";
      updatePlayerButtons();
      return;
    }

    message.textContent = "Loading schedule setting...";
    controlUnsubscribe = onSnapshot(controlRef, (snapshot) => {
      enabled = snapshot.exists() ? snapshot.data().enabled : true;
      if (typeof enabled !== "boolean") {
        showError(new Error("The Firestore 'enabled' field is not a boolean."));
        toggleButton.disabled = true;
        return;
      }
      controlStateReady = true;
      toggleButton.disabled = false;
      stateLabel.textContent = enabled ? "SCHEDULE ON" : "SCHEDULE OFF";
      stateLabel.classList.toggle("remote-off", !enabled);
      toggleButton.textContent = enabled ? "Turn schedule off" : "Turn schedule on";
      toggleButton.setAttribute("aria-pressed", String(enabled));
      message.textContent = enabled
        ? "The next scheduled run is allowed to play."
        : "Scheduled runs will stop before Spotify launches.";
      message.classList.remove("remote-error");
    }, (error) => {
      controlStateReady = false;
      toggleButton.disabled = true;
      showError(error);
    });

    remoteUnsubscribe = onSnapshot(remoteRef, (snapshot) => {
      const data = snapshot.exists() ? snapshot.data() : {};
      const seenAt = data.lastSeenAt?.toMillis?.() ?? 0;
      agentOnline = Boolean(data.agentOnline && seenAt && Date.now() - seenAt < 40000);
      spotifyApiReady = Boolean(data.spotifyApiReady);
      hasDevice = Boolean(data.deviceName && data.deviceName !== "No device");
      isPlaying = Boolean(data.isPlaying);

      agentState.textContent = !agentOnline
        ? "AGENT OFFLINE"
        : spotifyApiReady ? "AGENT ONLINE" : "SPOTIFY API ERROR";
      agentState.classList.toggle("agent-ready", agentOnline && spotifyApiReady);
      playerDevice.textContent = !agentOnline
        ? "Laptop agent is offline. Start the agent while the laptop is awake."
        : spotifyApiReady
          ? `Connected to ${data.deviceName || "Spotify"}`
          : "Laptop agent is running, but Spotify authorization is unavailable.";
      playerTrack.textContent = data.trackName || "Nothing Playing";
      playerArtist.textContent = data.artistNames || "Spotify is idle or paused";
      if (Number.isInteger(data.volumePercent)) {
        volumeSlider.value = String(data.volumePercent);
        volumeValue.textContent = `${data.volumePercent}%`;
      }

      if (pendingRequestId && data.completedRequestId === pendingRequestId) {
        pendingRequestId = null;
        if (data.commandStatus === "success") {
          playerMessage.textContent = data.commandMessage || "Spotify command completed.";
          playerMessage.classList.remove("remote-error");
        } else {
          showPlayerError(data.commandMessage || "Spotify command failed.");
        }
      } else if (pendingRequestId && data.processingRequestId === pendingRequestId) {
        playerMessage.textContent = data.commandMessage || "Laptop is working on the command...";
      } else if (!pendingRequestId) {
        playerMessage.textContent = agentOnline
          ? "Spotify controls are ready."
          : "Controls are unavailable while the laptop is asleep or the agent is stopped.";
        playerMessage.classList.remove("remote-error");
      }
      updatePlayerButtons();
    }, (error) => {
      agentOnline = false;
      spotifyApiReady = false;
      updatePlayerButtons();
      showPlayerError(error.message || "Could not read remote Spotify status.");
    });
  }, showError);
}

startControl().catch(showError);
