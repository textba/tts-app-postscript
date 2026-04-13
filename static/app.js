// --- Debug logging ---
const debugLog = document.getElementById("debugLog");
function dbg(msg) {
  const ts = new Date().toLocaleTimeString();
  const line = `[${ts}] ${msg}`;
  console.log(line);
  if (debugLog) {
    debugLog.textContent += line + "\n";
    debugLog.scrollTop = debugLog.scrollHeight;
  }
}

// --- Elements ---
const speakBtn = document.getElementById("speak");
const player = document.getElementById("player");
const videoPlayer = document.getElementById("videoPlayer");
const downloadBtn = document.getElementById("download");
const downloadVideo = document.getElementById("downloadVideo");
const status = document.getElementById("status");
const elVoiceEl = document.getElementById("elVoice");
const orientationEl = document.getElementById("orientation");
const resolutionEl = document.getElementById("resolution");
const generateVideoEl = document.getElementById("generateVideo");
const ttsText = document.getElementById("ttsText");

const featureSelect = document.getElementById("featureSelect");
const featureDescription = document.getElementById("featureDescription");
const operatorTags = document.getElementById("operatorTags");
const featureFields = document.getElementById("featureFields");
const runPsBtn = document.getElementById("runPsBtn");
const psResultArea = document.getElementById("psResultArea");
const psResult = document.getElementById("psResult");
const viewSourceBtn = document.getElementById("viewSourceBtn");
const psSourceCode = document.getElementById("psSourceCode");

const aiQuestion = document.getElementById("aiQuestion");
const aiAnswer = document.getElementById("aiAnswer");
const askAiBtn = document.getElementById("askAiBtn");
const aiLengthMode = document.getElementById("aiLengthMode");
const aiChars = document.getElementById("aiChars");
const aiDuration = document.getElementById("aiDuration");
const aiCharsLabel = document.getElementById("aiCharsLabel");
const aiDurationLabel = document.getElementById("aiDurationLabel");

let currentMode = "ps";

// --- Mode tabs ---
document.querySelectorAll(".mode-tab").forEach(tab => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".mode-tab").forEach(t => t.classList.remove("active"));
    tab.classList.add("active");
    currentMode = tab.dataset.mode;

    document.getElementById("modePs").hidden = currentMode !== "ps";
    const modeAi = document.getElementById("modeAi");
    if (modeAi) modeAi.hidden = currentMode !== "ai";

    if (currentMode === "ai") loadHistory();
  });
});

// --- PostScript feature UI ---
function renderFeature() {
  const fid = featureSelect.value;
  const feature = FEATURES.find(f => f.id === fid);
  if (!feature) return;

  featureDescription.textContent = feature.description;

  operatorTags.innerHTML = feature.operators
    .map(op => `<span class="op-tag">${op}</span>`)
    .join("");

  featureFields.innerHTML = feature.fields
    .map(field => `
      <label>
        ${field.label}
        <input type="${field.type || 'text'}" id="field_${field.name}"
               placeholder="${field.placeholder || ''}" />
      </label>
    `).join("");

  psResultArea.hidden = true;
  psSourceCode.hidden = true;
}

featureSelect.addEventListener("change", renderFeature);
renderFeature();

// --- Run PostScript ---
runPsBtn.addEventListener("click", async () => {
  const fid = featureSelect.value;
  const feature = FEATURES.find(f => f.id === fid);
  if (!feature) return;

  const body = {};
  for (const field of feature.fields) {
    const el = document.getElementById(`field_${field.name}`);
    const val = el ? el.value.trim() : "";
    if (!val) {
      status.textContent = `Please fill in: ${field.label}`;
      return;
    }
    body[field.name] = val;
  }

  runPsBtn.disabled = true;
  status.textContent = "Executing PostScript via Ghostscript...";
  dbg(`PS: Running feature=${fid} with ${JSON.stringify(body)}`);

  try {
    const t0 = Date.now();
    const res = await fetch(`/ps/${fid}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    dbg(`PS: Response status=${res.status} time=${((Date.now()-t0)/1000).toFixed(1)}s`);
    if (!res.ok) throw new Error(data.error || "PostScript execution failed");

    psResult.textContent = data.result;
    psResultArea.hidden = false;
    ttsText.value = data.result;
    status.textContent = `PostScript executed successfully. Result: ${data.result}`;
    dbg(`PS: Result = "${data.result}"`);
  } catch (e) {
    dbg(`PS ERROR: ${e.message}`);
    status.textContent = "Error: " + e.message;
  } finally {
    runPsBtn.disabled = false;
  }
});

// --- View source ---
viewSourceBtn.addEventListener("click", async () => {
  if (!psSourceCode.hidden) {
    psSourceCode.hidden = true;
    return;
  }
  const fid = featureSelect.value;
  try {
    const res = await fetch(`/ps-source/${fid}`);
    const data = await res.json();
    psSourceCode.textContent = data.source;
    psSourceCode.hidden = false;
  } catch (e) {
    status.textContent = "Error loading source: " + e.message;
  }
});

// --- History ---
const historyList = document.getElementById("historyList");

async function loadHistory() {
  if (!historyList) return;
  try {
    const res = await fetch("/history");
    const items = await res.json();
    if (items.length === 0) {
      historyList.innerHTML = '<div class="history-empty">No previous questions yet.</div>';
      return;
    }
    historyList.innerHTML = items.map(item => `
      <div class="history-item" data-id="${item.id}" data-question="${item.question.replace(/"/g, '&quot;')}" data-answer="${item.answer.replace(/"/g, '&quot;')}">
        <span class="history-item-text">${item.question}</span>
        <button class="history-delete" data-id="${item.id}" title="Delete">x</button>
      </div>
    `).join("");
  } catch (e) {
    historyList.innerHTML = '<div class="history-empty">Failed to load history.</div>';
  }
}

if (historyList) {
  historyList.addEventListener("click", async (e) => {
    const delBtn = e.target.closest(".history-delete");
    if (delBtn) {
      e.stopPropagation();
      await fetch(`/history/${delBtn.dataset.id}`, { method: "DELETE" });
      loadHistory();
      return;
    }
    const item = e.target.closest(".history-item");
    if (item) {
      aiQuestion.value = item.dataset.question;
      aiAnswer.value = item.dataset.answer;
      aiAnswer.removeAttribute("readonly");
      status.textContent = "Loaded previous question.";
    }
  });
  loadHistory();
}

// --- AI length toggle ---
if (aiLengthMode) {
  aiLengthMode.addEventListener("change", () => {
    const byChars = aiLengthMode.value === "characters";
    aiCharsLabel.hidden = !byChars;
    aiDurationLabel.hidden = byChars;
  });
}

// --- Ask AI ---
if (askAiBtn) {
  askAiBtn.addEventListener("click", async () => {
    const question = aiQuestion.value.trim();
    if (!question) {
      status.textContent = "Enter a question first.";
      return;
    }
    askAiBtn.disabled = true;
    aiAnswer.value = "";
    status.textContent = "Asking AI...";

    const body = { question };
    if (aiLengthMode.value === "characters") {
      body.target_chars = parseInt(aiChars.value, 10);
    } else {
      body.target_duration = parseInt(aiDuration.value, 10);
    }

    try {
      const res = await fetch("/ask-ai", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "AI request failed");
      aiAnswer.value = data.text;
      aiAnswer.removeAttribute("readonly");
      loadHistory();
      status.textContent = "AI answered. Edit if needed, then speak.";
    } catch (e) {
      status.textContent = "Error: " + e.message;
    } finally {
      askAiBtn.disabled = false;
    }
  });
}

// --- Get text for TTS ---
function getTextForSynthesis() {
  if (currentMode === "ps") return ttsText.value.trim();
  if (currentMode === "ai") return (aiAnswer ? aiAnswer.value.trim() : "");
  return "";
}

// --- Speak / Generate ---
speakBtn.addEventListener("click", async () => {
  const text = getTextForSynthesis();
  if (!text) {
    status.textContent = currentMode === "ai"
      ? "Ask AI a question first."
      : "Run a PostScript feature first, or type text to speak.";
    return;
  }
  speakBtn.disabled = true;
  downloadVideo.hidden = true;
  const wantsVideo = generateVideoEl.checked;
  status.textContent = wantsVideo ? "Generating video..." : "Synthesizing speech...";

  try {
    const body = {
      text,
      el_voice_id: elVoiceEl.value,
    };
    if (wantsVideo) {
      body.generate_video = true;
      body.orientation = orientationEl.value;
      body.resolution = resolutionEl.value;
    }

    dbg(`SYNTH: mode=${currentMode} voice=${body.el_voice_id} text_len=${text.length} video=${wantsVideo}`);
    const t0 = Date.now();
    const res = await fetch("/synthesize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    dbg(`SYNTH: Response status=${res.status} time=${((Date.now()-t0)/1000).toFixed(1)}s`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Failed");

    downloadBtn.href = data.mp3_url;
    downloadBtn.hidden = false;

    if (data.video_url) {
      downloadVideo.href = data.video_url;
      downloadVideo.hidden = false;
      videoPlayer.src = data.video_url;
      videoPlayer.hidden = false;
      player.hidden = true;
      player.pause();
      videoPlayer.load();
      await new Promise((resolve, reject) => {
        videoPlayer.oncanplaythrough = resolve;
        videoPlayer.onerror = () => reject(new Error("Video failed to load"));
      });
      await videoPlayer.play();
    } else {
      videoPlayer.hidden = true;
      player.hidden = false;
      player.src = data.url;
      player.load();
      await new Promise((resolve, reject) => {
        player.oncanplaythrough = resolve;
        player.onerror = () => reject(new Error("Audio failed to load"));
      });
      await player.play();
    }
    status.textContent = "Playing.";
  } catch (e) {
    dbg(`SYNTH ERROR: ${e.message}`);
    status.textContent = "Error: " + e.message;
  } finally {
    speakBtn.disabled = false;
  }
});
