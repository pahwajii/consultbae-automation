const form = document.querySelector("#audio-form");
const recordBtn = document.querySelector("#record-btn");
const stopBtn = document.querySelector("#stop-btn");
const fileInput = document.querySelector("#file-input");
const preview = document.querySelector("#preview");
const recordingStatus = document.querySelector("#recording-status");
const submitStatus = document.querySelector("#submit-status");
const submitBtn = document.querySelector("#submit-btn");

const fields = {
  duration: document.querySelector("#duration"),
  sampleRate: document.querySelector("#sample-rate"),
  bitrate: document.querySelector("#bitrate"),
  loudness: document.querySelector("#loudness"),
  quality: document.querySelector("#quality"),
  durationSeconds: document.querySelector("#duration_seconds"),
  sampleRateHz: document.querySelector("#sample_rate_hz"),
  bitrateKbps: document.querySelector("#bitrate_kbps"),
  loudnessDb: document.querySelector("#loudness_db"),
  qualityLabel: document.querySelector("#quality_label"),
  qualityNotes: document.querySelector("#quality_notes"),
};

let recorder;
let chunks = [];
let selectedBlob;
let selectedFilename = "recording.webm";

function setStatus(message, isError = false) {
  recordingStatus.textContent = message;
  recordingStatus.style.color = isError ? "#b91c1c" : "#475569";
}

function qualityFromMetrics(duration, loudnessDb) {
  if (!duration || duration < 1) {
    return ["Too short", "Audio is shorter than 1 second."];
  }
  if (loudnessDb < -45) {
    return ["Very quiet", "Average loudness is below -45 dBFS."];
  }
  if (loudnessDb > -6) {
    return ["Likely clipped", "Average loudness is high; clipping is possible."];
  }
  if (loudnessDb < -32) {
    return ["Quiet", "Usable but quieter than preferred."];
  }
  return ["Good", "Duration and loudness are in a reasonable range."];
}

async function extractMetadata(blob) {
  const arrayBuffer = await blob.arrayBuffer();
  const audioContext = new AudioContext();
  let decoded;
  try {
    decoded = await audioContext.decodeAudioData(arrayBuffer.slice(0));
  } finally {
    await audioContext.close();
  }

  const duration = decoded.duration;
  const sampleRate = decoded.sampleRate;
  const bitrate = duration > 0 ? (blob.size * 8) / duration / 1000 : 0;
  let sumSquares = 0;
  let samples = 0;
  for (let channel = 0; channel < decoded.numberOfChannels; channel += 1) {
    const data = decoded.getChannelData(channel);
    const step = Math.max(1, Math.floor(data.length / 200000));
    for (let i = 0; i < data.length; i += step) {
      const sample = data[i];
      sumSquares += sample * sample;
      samples += 1;
    }
  }
  const rms = Math.sqrt(sumSquares / Math.max(samples, 1));
  const loudnessDb = 20 * Math.log10(Math.max(rms, 0.000001));
  const [qualityLabel, qualityNotes] = qualityFromMetrics(duration, loudnessDb);

  fields.duration.textContent = `${duration.toFixed(2)}s`;
  fields.sampleRate.textContent = `${sampleRate} Hz`;
  fields.bitrate.textContent = `${bitrate.toFixed(1)} kbps`;
  fields.loudness.textContent = `${loudnessDb.toFixed(1)} dBFS`;
  fields.quality.textContent = qualityLabel;

  fields.durationSeconds.value = duration.toFixed(4);
  fields.sampleRateHz.value = String(sampleRate);
  fields.bitrateKbps.value = bitrate.toFixed(2);
  fields.loudnessDb.value = loudnessDb.toFixed(2);
  fields.qualityLabel.value = qualityLabel;
  fields.qualityNotes.value = qualityNotes;
  submitBtn.disabled = false;
}

async function selectBlob(blob, filename) {
  selectedBlob = blob;
  selectedFilename = filename;
  preview.src = URL.createObjectURL(blob);
  submitBtn.disabled = true;
  setStatus("Extracting audio metadata...");
  try {
    await extractMetadata(blob);
    setStatus(`Ready to submit ${filename}.`);
  } catch (error) {
    selectedBlob = null;
    submitBtn.disabled = true;
    setStatus("Could not decode this audio in the browser. Try a WAV, MP3, M4A, OGG, or WebM file.", true);
  }
}

recordBtn.addEventListener("click", async () => {
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    setStatus("Browser recording is not supported here. Upload an audio file instead.", true);
    return;
  }
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  chunks = [];
  recorder = new MediaRecorder(stream);
  recorder.addEventListener("dataavailable", (event) => {
    if (event.data.size > 0) {
      chunks.push(event.data);
    }
  });
  recorder.addEventListener("stop", async () => {
    stream.getTracks().forEach((track) => track.stop());
    const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
    await selectBlob(blob, "browser-recording.webm");
  });
  recorder.start();
  recordBtn.disabled = true;
  stopBtn.disabled = false;
  setStatus("Recording...");
});

stopBtn.addEventListener("click", () => {
  if (recorder && recorder.state !== "inactive") {
    recorder.stop();
  }
  recordBtn.disabled = false;
  stopBtn.disabled = true;
});

fileInput.addEventListener("change", async () => {
  const file = fileInput.files[0];
  if (file) {
    await selectBlob(file, file.name);
  }
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedBlob) {
    setStatus("Select or record audio before submitting.", true);
    return;
  }
  submitStatus.textContent = "Submitting...";
  submitBtn.disabled = true;
  const data = new FormData(form);
  data.set("audio", selectedBlob, selectedFilename);
  const response = await fetch("/submit-audio", {
    method: "POST",
    body: data,
  });
  const result = await response.json();
  if (!response.ok || !result.ok) {
    submitStatus.textContent = result.error || "Submit failed.";
    submitBtn.disabled = false;
    return;
  }
  submitStatus.textContent = "Saved. Refreshing list...";
  window.location.reload();
});

