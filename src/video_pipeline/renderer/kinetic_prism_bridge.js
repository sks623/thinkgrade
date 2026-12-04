let videoRows = [];
let videoQuestions = [];
let videoFrameCount = 1;

function makeVideoSlice(timeSec) {
  const frame = Math.max(0, Math.min(videoFrameCount - 1, Math.floor(timeSec * 30)));
  const row = videoRows.find((item) => frame >= item.start && frame < item.start + item.length)
    || videoRows[videoRows.length - 1];
  const index = row.item;
  const bd = bounds();
  let phase = 'end', phaseIndex = 5, phaseTime = 0, phaseDur = row.length / 30;
  let phaseP = 0;
  let syncedNoteIndex;
  let syncedNoteProgress = 0;
  let isEnd = false;

  if (index === null || index === undefined || row.kind === 'outro') {
    isEnd = true;
    phase = 'end';
    phaseTime = (frame - row.start) / 30;
    phaseDur = Math.max(0.001, row.length / 30);
    phaseP = clamp(phaseTime / phaseDur, 0, 1);
    const lastIdx = Math.max(0, videoQuestions.length - 1);
    const lastMcq = videoQuestions[lastIdx];
    return {
      isEnd,
      index: lastIdx,
      mcq: lastMcq,
      cat: resolveCategory(lastMcq?.category),
      local: phaseTime,
      phase,
      phaseIndex,
      phaseTime,
      phaseDur,
      phaseP,
      bounds: bd,
    };
  }

  const questionRows = videoRows.filter((item) => item.item === index);
  const questionStart = questionRows[0].start;
  const questionEnd = Math.max(...questionRows.map((item) => item.start + item.length));
  const localFrame = frame - questionStart;
  const localTime = Math.max(0, localFrame / 30);
  const mcq = videoQuestions[index];
  const cat = resolveCategory(mcq.category);

  const rowStart = row.kind === 'reveal' ? (row.reveal_at ?? row.start) : row.start;
  phaseTime = Math.max(0, (frame - rowStart) / 30);
  phaseDur = Math.max(0.001, (row.start + row.length - rowStart) / 30);
  phaseP = clamp(phaseTime / phaseDur, 0, 1);

  if (row.kind === 'question') {
    if (phaseTime < PHASE.arrive) {
      phase = 'arrive';
      phaseIndex = 0;
      phaseP = clamp(phaseTime / PHASE.arrive, 0, 1);
    } else {
      phase = 'question';
      phaseIndex = 0;
      phaseTime = PHASE.arrive;
      phaseP = 1;
    }
  } else if (row.kind === 'paraphrase') {
    phase = 'question';
    phaseIndex = 0;
    phaseTime = PHASE.arrive;
    phaseP = 1;
  } else if (row.kind === 'wait') {
    phase = 'timer';
    phaseIndex = 1;
  } else if (row.kind === 'reveal') {
    phase = 'reveal';
    phaseIndex = 2;
  } else if (row.kind === 'explanation') {
    const explanationRows = questionRows.filter((item) => item.kind === 'explanation');
    const explanationStart = explanationRows[0].start;
    phase = 'explain';
    phaseIndex = 3;
    phaseTime = Math.max(0, (frame - explanationStart) / 30);
    phaseDur = Math.max(0.001, (questionEnd - explanationStart) / 30);
    phaseP = clamp(phaseTime / phaseDur, 0, 1);
    syncedNoteIndex = Number(row.cue?.bullet ?? explanationRows.indexOf(row));
    const noteStart = row.bullet_at ?? row.start;
    syncedNoteProgress = clamp((frame - noteStart) / 12, 0, 1);
  } else if (row.kind === 'glide') {
    phase = 'trans';
    phaseIndex = 4;
  }

  return {
    isEnd,
    index,
    mcq,
    cat,
    local: localTime,
    phase,
    phaseIndex,
    phaseTime,
    phaseDur,
    phaseP,
    bounds: bd,
    syncedNoteIndex,
    syncedNoteProgress,
  };
}

window.videoInit = (payload) => {
  master = document.getElementById('masterCanvas');
  ctx = master.getContext('2d', { alpha: false });
  master.width = 1920;
  master.height = 1080;
  state.resolution = 1080;
  state.timer = 5;
  state.explain = 8;
  state.mcqs = payload.mcqs;
  state.playing = false;
  state.exporting = false;
  state.musicOn = false;
  state.sfxOn = false;
  videoQuestions = payload.mcqs;
  videoRows = payload.rows;
  videoFrameCount = payload.frames;
  window.__videoSlice = makeVideoSlice;
  window.__outputDuration = payload.frames / 30;
  tryAutoLogo();
  initThree();
  if (!state.webgl) throw new Error('SwayamPrep 3D template requires a working Three.js canvas');
};

window.videoDraw = (timeSec) => {
  window.__lastSlice = makeVideoSlice(timeSec);
  window.__videoSlice = () => window.__lastSlice;
  renderFrame(Math.max(0, Math.min(timeSec, window.__outputDuration - 0.001)));
};
