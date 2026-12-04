// Attached inside the corridor template IIFE after its pure canvas renderer.
let timelineSlice = null;
let stationModels = [];
let briefingStarts = [];
let outputFrames = 1;

function installMovingObject(station, recipe) {
  if (!station || !recipe?.length) return;
  const palette = {silver:'#f2fbff', bronze:'#ffd166', teal:'#5cf5e4', steel:'#95baff', ink:'#5774a8'};
  const geometries = {
    box: () => new THREE.BoxGeometry(1,1,1), sphere: () => new THREE.SphereGeometry(.5,16,12),
    capsule: () => new THREE.CylinderGeometry(.35,.35,1,12), cylinder: () => new THREE.CylinderGeometry(.5,.5,1,16),
    cone: () => new THREE.ConeGeometry(.5,1,16), torus: () => new THREE.TorusGeometry(.4,.08,8,20),
    ico: () => new THREE.IcosahedronGeometry(.5,1)
  };
  const object = new THREE.Group();
  for (const part of recipe) {
    const mesh = new THREE.Mesh(geometries[part.type](), new THREE.MeshStandardMaterial(
      {color:palette[part.tone], metalness:.4, roughness:.28, emissive:palette[part.tone], emissiveIntensity:.58}));
    mesh.position.set(...part.at);
    mesh.scale.set(...part.scale);
    mesh.rotation.set(...part.rotate);
    mesh.userData = {motion:part.motion, position:mesh.position.clone(), rotation:mesh.rotation.clone()};
    object.add(mesh);
  }
  const box = new THREE.Box3().setFromObject(object);
  const center = box.getCenter(new THREE.Vector3());
  const size = box.getSize(new THREE.Vector3());
  object.position.copy(center.negate());
  const scaled = new THREE.Group();
  scaled.add(object);
  scaled.scale.setScalar(3.1 / Math.max(.01, size.x,size.y,size.z));
  const moving = new THREE.Group();
  moving.add(scaled);
  moving.userData.parts = object.children;
  station.sculptSlot.add(moving);
  station.swayamMoving = moving;
}

window.videoInit = ({items, recipes, briefings, frames}) => {
  state.resolution = 720;
  masterCanvas = document.getElementById('masterCanvas');
  masterCtx = masterCanvas.getContext('2d');
  state.mcqs = items;
  stationModels = items;
  briefingStarts = briefings;
  outputFrames = frames;
  state.sfxEnabled = false;
  buildCorridorScene();
  if (!state.hasWebGL) throw new Error('The corridor requires a working Three.js canvas');
  corridor3D.stations.slice(0,items.length).forEach((station,i) => installMovingObject(station, recipes[i]));
};

window.videoDraw = ({frame, station, phase, offset, length, active, phaseStart, fps}) => {
  const mcq = stationModels[station];
  let number = -1;
  const numberOffset = active < 0 ? 0 : Math.floor(active / 3) * 3;
  const view = {...mcq};
  if (phase === 'briefing') {
    view.explanationPoints = mcq.explanationPoints.slice(numberOffset, numberOffset+3);
    number = active < 0 ? -1 : active - numberOffset;
  }
  corridor3D.stations.forEach((s,i) => {
    if (!s.swayamMoving) return;
    const show = i === station && ['arrive','timer','reveal','briefing'].includes(phase);
    s.swayamMoving.visible = show;
    s.swayamMoving.rotation.y = (frame-phaseStart)/fps*.72;
    s.swayamMoving.position.y = Math.sin(frame/fps*1.5)*.13;
    if (show) {
      const t = (frame-phaseStart)/fps;
      for (const part of s.swayamMoving.userData.parts) {
        const rest = part.userData;
        part.position.copy(rest.position);
        part.rotation.copy(rest.rotation);
        if (rest.motion === 'spin') part.rotation.y += t*.95;
        if (rest.motion === 'drift') part.position.y += Math.sin(t*1.7)*.12;
        if (rest.motion === 'orbit') {
          part.position.x += Math.sin(t*1.2)*.16;
          part.position.z += (Math.cos(t*1.2)-1)*.16;
        }
      }
    }
    s.sculpture.visible = !show;
  });
  const phaseIndex = ['arrive','timer','reveal','briefing','glide','end'].indexOf(phase);
  const bulletFrames = briefingStarts[station] || [];
  timelineSlice = {
    isEndLockup:phase==='end', stationIndex:station, mcq:view, localTime:offset/fps,
    phase, phaseIndex, phaseTime:offset/fps, phaseDur:length/fps,
    phaseProgress:clamp(offset/Math.max(1,length),0,1),
    syncedBullet:number, numberOffset,
    bulletEntries:view.explanationPoints.map((_,i) => {
      const start = bulletFrames[numberOffset+i];
      return start === undefined || frame < start ? 0 : easeOutCubic(Math.min(1,(frame-start+1)/(fps*.24)));
    })
  };
  renderMasterFrame(frame/fps);
};
