const dropzone = document.getElementById('dropzone');
const fileInput = document.getElementById('fileInput');
const uploadError = document.getElementById('uploadError');

const panelUpload = document.getElementById('panel-upload');
const panelMark = document.getElementById('panel-mark');
const panelProcess = document.getElementById('panel-process');
const panelResult = document.getElementById('panel-result');

const step1 = document.getElementById('step-1');
const step2 = document.getElementById('step-2');
const step3 = document.getElementById('step-3');
const step4 = document.getElementById('step-4');

const canvas = document.getElementById('canvas');
const ctx = canvas.getContext('2d');
const clearBoxBtn = document.getElementById('clearBoxBtn');
const startBtn = document.getElementById('startBtn');

const progressFill = document.getElementById('progressFill');
const progressMsg = document.getElementById('progressMsg');

const resultVideo = document.getElementById('resultVideo');
const downloadLink = document.getElementById('downloadLink');
const startOverBtn = document.getElementById('startOverBtn');
const noAudioNote = document.getElementById('noAudioNote');

const panelHistory = document.getElementById('panel-history');
const historyList = document.getElementById('historyList');
const historyEmpty = document.getElementById('historyEmpty');
const refreshHistoryBtn = document.getElementById('refreshHistoryBtn');
const clearHistoryBtn = document.getElementById('clearHistoryBtn');

let state = {
  video_id: null,
  video_ext: null,
  origWidth: 0,
  origHeight: 0,
  frameImg: null,
  box: null, // in original pixel coords
};

// ---------- Upload ----------

dropzone.addEventListener('click', () => fileInput.click());
dropzone.addEventListener('dragover', (e) => { e.preventDefault(); dropzone.classList.add('drag'); });
dropzone.addEventListener('dragleave', () => dropzone.classList.remove('drag'));
dropzone.addEventListener('drop', (e) => {
  e.preventDefault();
  dropzone.classList.remove('drag');
  if (e.dataTransfer.files.length) handleFile(e.dataTransfer.files[0]);
});
fileInput.addEventListener('change', () => {
  if (fileInput.files.length) handleFile(fileInput.files[0]);
});

function showError(msg) {
  uploadError.textContent = msg;
  uploadError.classList.remove('hidden');
}

function handleFile(file) {
  uploadError.classList.add('hidden');
  const formData = new FormData();
  formData.append('video', file);

  dropzone.querySelector('.big').textContent = 'Uploading…';

  fetch('/upload', { method: 'POST', body: formData })
    .then(r => r.json())
    .then(data => {
      if (data.error) { showError(data.error); resetDropzoneLabel(); return; }
      state.video_id = data.video_id;
      state.video_ext = data.video_ext;
      state.origWidth = data.width;
      state.origHeight = data.height;
      loadFrameOntoCanvas(data.frame_url);
      goToStep(2);
    })
    .catch(() => { showError('Upload failed. Is the server running?'); resetDropzoneLabel(); });
}

function resetDropzoneLabel() {
  dropzone.querySelector('.big').textContent = 'Drop a video here, or click to choose one';
}

// ---------- Canvas marking ----------

function loadFrameOntoCanvas(url) {
  const img = new Image();
  img.onload = () => {
    state.frameImg = img;
    const maxW = 812; // matches panel inner width roughly
    const scale = Math.min(1, maxW / img.width);
    canvas.width = img.width * scale;
    canvas.height = img.height * scale;
    drawFrame();
  };
  img.src = url;
}

function drawFrame() {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(state.frameImg, 0, 0, canvas.width, canvas.height);
  if (state.box) {
    const b = toCanvasBox(state.box);
    ctx.strokeStyle = '#ff5757';
    ctx.lineWidth = 2;
    ctx.setLineDash([6, 4]);
    ctx.strokeRect(b.x, b.y, b.w, b.h);
    ctx.setLineDash([]);
    ctx.fillStyle = 'rgba(255,87,87,0.15)';
    ctx.fillRect(b.x, b.y, b.w, b.h);
  }
}

function toCanvasBox(box) {
  const scaleX = canvas.width / state.origWidth;
  const scaleY = canvas.height / state.origHeight;
  return { x: box.x * scaleX, y: box.y * scaleY, w: box.w * scaleX, h: box.h * scaleY };
}

function toOrigBox(cx, cy, cw, ch) {
  const scaleX = state.origWidth / canvas.width;
  const scaleY = state.origHeight / canvas.height;
  return {
    x: Math.round(cx * scaleX),
    y: Math.round(cy * scaleY),
    w: Math.round(cw * scaleX),
    h: Math.round(ch * scaleY),
  };
}

let dragging = false, startX = 0, startY = 0;

function getPos(e) {
  const rect = canvas.getBoundingClientRect();
  const clientX = e.touches ? e.touches[0].clientX : e.clientX;
  const clientY = e.touches ? e.touches[0].clientY : e.clientY;
  return {
    x: (clientX - rect.left) * (canvas.width / rect.width),
    y: (clientY - rect.top) * (canvas.height / rect.height),
  };
}

function onDown(e) {
  const p = getPos(e);
  dragging = true;
  startX = p.x; startY = p.y;
}
function onMove(e) {
  if (!dragging) return;
  const p = getPos(e);
  const x = Math.min(startX, p.x), y = Math.min(startY, p.y);
  const w = Math.abs(p.x - startX), h = Math.abs(p.y - startY);
  state.box = toOrigBox(x, y, w, h);
  drawFrame();
}
function onUp() {
  dragging = false;
  startBtn.disabled = !(state.box && state.box.w > 3 && state.box.h > 3);
}

canvas.addEventListener('mousedown', onDown);
canvas.addEventListener('mousemove', onMove);
window.addEventListener('mouseup', onUp);
canvas.addEventListener('touchstart', onDown);
canvas.addEventListener('touchmove', onMove);
window.addEventListener('touchend', onUp);

clearBoxBtn.addEventListener('click', () => {
  state.box = null;
  startBtn.disabled = true;
  drawFrame();
});

// ---------- Processing ----------

startBtn.addEventListener('click', () => {
  if (!state.box) return;
  goToStep(3);
  fetch('/process', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ video_id: state.video_id, video_ext: state.video_ext, box: state.box }),
  })
    .then(r => r.json())
    .then(() => pollProgress())
    .catch(() => { progressMsg.textContent = 'Could not start processing.'; });
});

function pollProgress() {
  fetch(`/progress/${state.video_id}`)
    .then(r => r.json())
    .then(data => {
      const pct = Math.round((data.progress || 0) * 100);
      progressFill.style.width = pct + '%';
      progressMsg.textContent = `${data.message || '...'} (${pct}%)`;

      if (data.status === 'done') {
        const url = `/download/${state.video_id}`;
        resultVideo.src = url;
        downloadLink.href = url;
        noAudioNote.classList.toggle('hidden', !/no audio/i.test(data.message || ''));
        goToStep(4);
        loadHistory();
      } else if (data.status === 'error') {
        progressMsg.textContent = 'Error: ' + data.error;
      } else {
        setTimeout(pollProgress, 900);
      }
    })
    .catch(() => setTimeout(pollProgress, 1500));
}

// ---------- Step nav ----------

function goToStep(n) {
  [panelUpload, panelMark, panelProcess, panelResult].forEach(p => p.classList.add('hidden'));
  [step1, step2, step3, step4].forEach(s => s.classList.remove('active', 'done'));

  if (n === 1) panelUpload.classList.remove('hidden');
  if (n === 2) panelMark.classList.remove('hidden');
  if (n === 3) panelProcess.classList.remove('hidden');
  if (n === 4) panelResult.classList.remove('hidden');

  for (let i = 1; i < n; i++) document.getElementById(`step-${i}`).classList.add('done');
  document.getElementById(`step-${n}`).classList.add('active');
}

startOverBtn.addEventListener('click', () => {
  state = { video_id: null, video_ext: null, origWidth: 0, origHeight: 0, frameImg: null, box: null };
  fileInput.value = '';
  resetDropzoneLabel();
  progressFill.style.width = '0%';
  noAudioNote.classList.add('hidden');
  goToStep(1);
});

// ---------- History / Gallery ----------

function escapeHtml(str) {
  const div = document.createElement('div');
  div.textContent = str;
  return div.innerHTML;
}

function loadHistory() {
  fetch('/history')
    .then(r => r.json())
    .then(entries => renderHistory(entries))
    .catch(() => {});
}

function renderHistory(entries) {
  if (!entries || entries.length === 0) {
    panelHistory.classList.add('hidden');
    return;
  }
  panelHistory.classList.remove('hidden');
  historyList.innerHTML = '';

  entries.forEach(entry => {
    const card = document.createElement('div');
    card.className = 'history-card';
    card.dataset.videoId = entry.video_id;

    const statusClass = entry.status === 'done' ? 'status-done'
      : entry.status === 'error' ? 'status-error'
      : entry.status === 'processing' ? 'status-processing'
      : 'status-uploaded';

    card.innerHTML = `
      <img src="${escapeHtml(entry.thumbnail || '')}" alt="" class="history-thumb" loading="lazy">
      <div class="history-info">
        <p class="history-name">${escapeHtml(entry.original_name || 'Unknown')}</p>
        <span class="history-status ${statusClass}">${entry.status}</span>
      </div>
      <div class="history-actions">
        ${entry.status === 'done' ? '<button class="small" data-action="download">Download</button>' : ''}
        ${entry.input_url ? '<button class="secondary small" data-action="view-original">Original</button>' : ''}
        ${entry.status !== 'processing' ? '<button class="secondary small danger" data-action="delete">Delete</button>' : ''}
      </div>`;

    card.querySelectorAll('button').forEach(btn => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const action = btn.dataset.action;
        if (action === 'download') {
          triggerDownload(entry.video_id);
        } else if (action === 'view-original') {
          window.open(entry.input_url, '_blank');
        } else if (action === 'delete') {
          deleteHistoryEntry(entry.video_id, card);
        }
      });
    });

    historyList.appendChild(card);
  });
}

function triggerDownload(videoId) {
  const a = document.createElement('a');
  a.href = `/download/${videoId}`;
  a.download = 'watermark_removed.mp4';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

function deleteHistoryEntry(videoId, cardElement) {
  fetch(`/history/${videoId}`, { method: 'DELETE' })
    .then(r => r.json())
    .then(data => {
      if (data.ok) {
        cardElement.remove();
        if (historyList.children.length === 0) {
          panelHistory.classList.add('hidden');
        }
      }
    })
    .catch(() => {});
}

refreshHistoryBtn.addEventListener('click', loadHistory);

clearHistoryBtn.addEventListener('click', () => {
  if (!confirm('Delete all history entries?')) return;
  const ids = [...historyList.querySelectorAll('.history-card')]
    .map(el => el.dataset.videoId)
    .filter(Boolean);
  Promise.all(ids.map(id =>
    fetch(`/history/${id}`, { method: 'DELETE' }).then(r => r.json())
  )).then(() => loadHistory()).catch(() => {});
});

loadHistory();
