import React, {useLayoutEffect, useRef} from 'react';
import {AbsoluteFill, Img, staticFile, useCurrentFrame} from 'remotion';
import * as THREE from 'three';
import './v3.css';

const LIMIT = (x) => Math.max(0, Math.min(1, x));
const ease = (x) => 1 - (1 - LIMIT(x)) ** 3;
const angle = (x) => x * Math.PI * 2;
const geometry = {
  box: () => new THREE.BoxGeometry(1, 1, 1),
  sphere: () => new THREE.SphereGeometry(.5, 32, 24),
  capsule: () => new THREE.CapsuleGeometry(.33, .48, 16, 30),
  cone: () => new THREE.ConeGeometry(.5, 1, 40),
  cylinder: () => new THREE.CylinderGeometry(.5, .5, 1, 40),
  torus: () => new THREE.TorusGeometry(.38, .095, 16, 60),
  ico: () => new THREE.IcosahedronGeometry(.54, 1),
};
const tones = {bronze: 0xad7853, silver: 0xb8c7c2, teal: 0x316e67, steel: 0x596c80, ink: 0x303833};

export function V3Asset({recipe = [], index = 0}) {
  const frame = useCurrentFrame();
  const canvas = useRef(null);
  const state = useRef(null);
  useLayoutEffect(() => {
    const renderer = new THREE.WebGLRenderer({canvas:canvas.current, alpha:true, antialias:true, preserveDrawingBuffer:true});
    renderer.setSize(800, 720, false);
    renderer.setClearColor(0, 0);
    const scene = new THREE.Scene();
    const object = new THREE.Group();
    const posed = new THREE.Group();
    object.add(posed);
    scene.add(object, new THREE.HemisphereLight(0xe0ece2, 0x2b3b39, 2.2));
    const key = new THREE.DirectionalLight(index % 2 ? 0xffd3a2 : 0xbcf3e4, 2.4);
    const rim = new THREE.DirectionalLight(0xe09360, 1.5);
    key.position.set(-3, 4, 6);
    rim.position.set(3, 2, -5);
    scene.add(key, rim);
    const meshes = recipe.map(entry => {
      const mesh = new THREE.Mesh(geometry[entry.type](), new THREE.MeshStandardMaterial({
        color:tones[entry.tone], metalness:.42, roughness:.49
      }));
      mesh.position.fromArray(entry.at);
      mesh.scale.fromArray(entry.scale);
      mesh.rotation.set(...entry.rotate);
      posed.add(mesh);
      return [mesh, entry];
    });
    const bounds = new THREE.Box3().setFromObject(posed);
    if (!bounds.isEmpty()) {
      posed.position.copy(bounds.getCenter(new THREE.Vector3())).negate();
      object.scale.setScalar(6.2 / Math.max(...bounds.getSize(new THREE.Vector3()).toArray(), .4));
    }
    const camera = new THREE.OrthographicCamera(-4.75, 4.75, 4.27, -4.27, .1, 60);
    camera.position.set(index % 2 ? 7 : 6, 3, 13);
    camera.lookAt(0, 0, 0);
    state.current = {renderer, scene, camera, object, meshes};
    return () => {
      for (const [mesh] of meshes) {mesh.geometry.dispose(); mesh.material.dispose();}
      renderer.dispose();
      state.current = null;
    };
  }, [recipe, index]);
  useLayoutEffect(() => {
    const {renderer, scene, camera, object, meshes} = state.current;
    const phase = angle(frame / 16);
    object.rotation.y = -.17 + Math.sin(phase) * .08;
    object.rotation.x = .05 + Math.cos(phase) * .035;
    for (const [mesh, entry] of meshes) {
      if (entry.motion === 'spin') mesh.rotation.y = entry.rotate[1] + phase;
      if (entry.motion === 'drift') mesh.position.y = entry.at[1] + Math.sin(phase) * .16;
      if (entry.motion === 'orbit') {
        mesh.position.x = entry.at[0] + Math.sin(phase) * .26;
        mesh.position.z = entry.at[2] + (Math.cos(phase) - 1) * .26;
      }
    }
    renderer.render(scene, camera);
  }, [frame, recipe, index]);
  return <canvas ref={canvas} width={800} height={720}/>;
}

const Brand = () => <div className="v3-brand"><b>SP</b>SwayamPrep</div>;

function Opening({frame, scene, count, edition, thumbnail}) {
  const closing = scene.kind === 'outro' && !thumbnail;
  const index = scene.intro_index ?? 0;
  const local = frame - scene.start;
  const hook = (frame < 150 || thumbnail) && !closing;
  const step = Math.floor(local / 90) + index;
  const enter = thumbnail ? 1 : ease((hook ? frame : local % 90) / 19);
  const words = closing ? ['Keep preparing.', 'See you next edition.'] : hook
    ? ['Current affairs,', 'one question at a time.']
    : [['Ready to revise?', 'Start with today.'], ['Daily revision.', 'UPSC & OPSC.'],
      ['Think it through.', 'Then check the answer.'], ['Keep learning.', 'Bring a study partner.'],
      ['What challenged you?', 'Tell us in the comments.'], ['Daily practice.', 'Build the habit.']][index % 6];
  const headings = !hook && !closing && scene.cue?.label?.includes('PDF') ? ['Daily PDF', 'Telegram link in description'] : words;
  return <div className={'v3-intro panel-' + ((step % 3 + 3) % 3)}>
    <Brand/>
    <div className="v3-intro-mast" style={{opacity:.74+.26*enter, transform:`translateY(${16*(1-enter)}px)`}}>
      <time>{edition}</time><h1>{headings[0]}<br/>{headings[1]}</h1>
      {!closing && <div className="v3-issue-count">{count} {count === 1 ? 'question' : 'questions'} <i/> English + Odia</div>}
    </div>
    <div className="v3-opening-board" style={{transform:`translateX(${(1-enter)*152}px) rotate(${-10+enter*6}deg)`}} aria-hidden="true">
      <div className="board-top"><span/><span/></div>
      <div className="board-prompt"><i/><i/></div>
      {['A','B','C','D'].map((l, i)=><div className="board-row" key={l} style={{opacity:.3+.7*ease(enter*1.5-i/12)}}><b>{l}</b><i/></div>)}
      <svg className="board-trace" viewBox="0 0 420 100"><path d="M8 75C104 34 206 55 305 33Q360 22 409 11" pathLength="1"
        strokeDasharray="1" strokeDashoffset={1-ease((hook ? frame-8 : local%90-5)/32)} /></svg>
    </div>
  </div>;
}

function SpokenQuestion({text, spans, frame}) {
  let index = -1;
  const active = spans.find(w => Math.ceil(w.start*30-1e-9) <= frame && frame < Math.ceil(w.end*30-1e-9));
  const heard = (i) => spans.some(w => w.first <= i && i <= w.last && Math.ceil(w.end*30-1e-9) <= frame);
  return <>{text.split(/(\s+)/).map((word, part) => {
    if (/^\s*$/.test(word) || !/[\p{L}\p{N}]/u.test(word)) return word;
    index++;
    const live = active && active.first <= index && index <= active.last;
    const ink = live ? ease((frame-Math.ceil(active.start*30-1e-9)+1)/
      Math.max(1, Math.min(10, Math.ceil((active.end-active.start)*30)))) : 0;
    return <span key={part} data-word={index} className={live ? 'speaking' : heard(index) ? 'spoken' : ''}>
      {word}{live && <i aria-hidden="true" style={{transform:`scaleX(${ink})`}}/>}</span>;
  })}</>;
}

function Clock({local, length}) {
  const remain = Math.ceil((length-local) / 30);
  const sweep = local / length;
  return <div className="v3-clock" aria-label={`${remain} seconds remaining`}>
    <svg viewBox="0 0 72 72" aria-hidden="true">
      <circle className="rail" cx="36" cy="36" r="31"/>
      <circle className="sweep" cx="36" cy="36" r="31" pathLength="1" strokeDasharray="1" strokeDashoffset={sweep}
        transform="rotate(-90 36 36)"/>
    </svg><b>{remain}</b></div>;
}

function Quiz({item, scene, count, frame}) {
  const mark = Number.isInteger(scene.reveal_at) && frame >= scene.reveal_at;
  const textSize = item.question_en.length > 210 ? 37 : item.question_en.length > 143 ? 44 : 52;
  const optionSize = Math.max(...Object.values(item.options).map(x=>x.length)) > 74 ? 26 : 32;
  return <div className="v3-quiz">
    <div className="v3-quiz-meta"><span>{String(scene.item+1).padStart(2,'0')} <small>/ {String(count).padStart(2,'0')}</small></span></div>
    {scene.kind === 'wait' && <Clock local={frame-scene.start} length={scene.length}/>}
    <h2 style={{fontSize:textSize}}><SpokenQuestion text={item.question_en} spans={scene.kind==='question' ? scene.spoken_spans : []} frame={frame}/></h2>
    <ol className="v3-options" style={{fontSize:optionSize}}>
      {Object.entries(item.options).map(([letter, option]) => {
        const correct = mark && letter === item.correct_option;
        return <li key={letter} data-option={letter} data-correct={correct || undefined} className={correct ? 'correct' : ''}>
          <b>{letter}</b><span>{option}</span>
          {correct && <svg className="v3-check" viewBox="0 0 52 52" aria-label="Correct answer"><path d="M9 28l11 11 24-25"
            pathLength="1" strokeDasharray="1" strokeDashoffset={1-ease((frame-scene.reveal_at+1)/13)}/></svg>}
        </li>;
      })}
    </ol>
  </div>;
}

function Teaching({scene, item, scenes, frame, backgrounds}) {
  const index = scene.item;
  const current = scene.cue.bullet;
  const prior = scenes.filter(s => s.kind==='explanation' && s.item===index);
  const start = prior[0].start;
  const sheet = Math.max(0, Math.floor((frame < scene.bullet_at ? current-1 : current) / 4)) * 4;
  const visible = prior.slice(sheet, sheet+4).filter(s=>frame >= s.bullet_at);
  const tick = (frame-start) / 30;
  return <div className="v3-teaching" data-theme={scene.cue.theme}>
    {backgrounds[item.question_id]?.length > 0 && <Img className="v3-model" src={staticFile(`v3-backgrounds/${index}/${Math.floor(tick*2)%16}.png`)}
      style={{transform:`translateX(${Math.sin(tick*.47)*12}px)`}}/>}
    <div className="v3-shade"/>
    <ul>{visible.map(s => {
      const live = s.beat_id===scene.beat_id;
      const local = frame-s.bullet_at;
      const appearance = ease(local/20);
      const pen = ease((local-11)/24);
      return <li key={s.beat_id} className={live ? 'active' : ''} data-bullet={s.cue.bullet_id}>
        <span className="v3-bullet-mark" aria-hidden="true"/>
        <div style={live ? {clipPath:`inset(0 ${(1-appearance)*100}% 0 0)`} : {}}>
          {s.cue.group !== "Today's news" && <small>{s.cue.group}</small>}
          <span className="v3-bullet-text" style={{backgroundSize:`${live ? pen*100 : 0}% 3px`}}>{s.cue.label}</span>
        </div>
      </li>;
    })}</ul>
  </div>;
}

export function V3Episode({edition, items, scenes, backgrounds={}, thumbnail=false}) {
  const frame = useCurrentFrame();
  const scene = scenes.find(s=>frame >= s.start && frame < s.start+s.length) || scenes[0];
  const item = items[scene.item];
  return <AbsoluteFill className={'v3-root v3-' + scene.kind}>
    {thumbnail || !item ? <Opening scene={scene} frame={frame} count={items.length} edition={edition} thumbnail={thumbnail}/>
      : scene.kind === 'explanation' ? <Teaching scene={scene} item={item} scenes={scenes} frame={frame} backgrounds={backgrounds}/>
      : <Quiz scene={scene} item={item} count={items.length} frame={frame}/>}
  </AbsoluteFill>;
}
