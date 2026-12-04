import React, {useLayoutEffect, useRef} from 'react';
import {AbsoluteFill, Composition, Easing, Img, interpolate, registerRoot, staticFile, useCurrentFrame} from 'remotion';
import * as THREE from 'three';
import {TeachingAsset, TeachingEpisode} from './teaching.jsx';
import {V3Asset, V3Episode} from './v3.jsx';
import '@fontsource/noto-sans-oriya/400.css';
import './theme.css';

const Watch3D = () => {
  const canvas = useRef(null);
  const state = useRef(null);
  const frame = useCurrentFrame();
  useLayoutEffect(() => {
    const renderer = new THREE.WebGLRenderer({canvas: canvas.current, alpha: true, antialias: true, preserveDrawingBuffer: true});
    renderer.setSize(192, 192, false);
    renderer.setClearColor(0, 0);
    const scene = new THREE.Scene();
    const group = new THREE.Group();
    scene.add(group, new THREE.AmbientLight(0xffffff, 2));
    const key = new THREE.DirectionalLight(0xffe6a4, 4);
    key.position.set(2, 4, 3);
    scene.add(key);
    const material = new THREE.MeshStandardMaterial({color: 0xffbf25, metalness: 0.56, roughness: 0.29});
    for (const z of [-0.13, 0.12]) {
      const mesh = new THREE.Mesh(new THREE.TorusGeometry(1.05, 0.11, 20, 64), material);
      mesh.position.z = z;
      group.add(mesh);
    }
    const face = new THREE.Mesh(new THREE.CircleGeometry(1, 64), new THREE.MeshStandardMaterial({color: 0x1a2630}));
    group.add(face);
    const inner = new THREE.Mesh(new THREE.TorusGeometry(0.73, 0.012, 12, 64),
      new THREE.MeshStandardMaterial({color: 0x469891}));
    inner.position.z = 0.03;
    group.add(inner);
    for (let n = 0; n < 12; n++) {
      const mark = new THREE.Mesh(new THREE.BoxGeometry(0.03, 0.12, 0.035), material);
      const angle = n / 12 * 2 * Math.PI;
      mark.position.set(0.85 * Math.sin(angle), 0.85 * Math.cos(angle), 0.10);
      mark.rotation.z = -angle;
      group.add(mark);
    }
    const crown = new THREE.Mesh(new THREE.BoxGeometry(0.35, 0.2, 0.26), material);
    crown.position.set(0, 1.25, 0);
    group.add(crown);
    const camera = new THREE.OrthographicCamera(-1.5, 1.5, 1.5, -1.5, 0.1, 20);
    camera.position.z = 6;
    state.current = {renderer, scene, camera, group};
    return () => {
      scene.traverse(obj => {
        obj.geometry?.dispose();
        obj.material?.dispose();
      });
      renderer.dispose();
      state.current = null;
    };
  }, []);
  useLayoutEffect(() => {
    const {renderer, scene, camera, group} = state.current;
    group.rotation.y = Math.sin(frame / 24 * 2 * Math.PI) * 0.32;
    group.rotation.x = -0.12 + Math.cos(frame / 24 * 2 * Math.PI) * 0.13;
    renderer.render(scene, camera);
  }, [frame]);
  return <canvas width={192} height={192} ref={canvas}/>;
};

const Brand = () => <div className="brand"><b>SP</b><span>SwayamPrep<span className="site">.in</span></span></div>;
const settle = (frame, duration = 14) => interpolate(frame, [0, duration], [0, 1], {
  extrapolateLeft:'clamp', extrapolateRight:'clamp', easing:Easing.out(Easing.cubic)
});
const watchImage = (frame) => staticFile('watch/' + String(Math.floor(frame / 2) % 24).padStart(2, '0') + '.png');
const displayCategory = (item) => item.category
  .replace(/^CHAPTER\s+\d+\s*[^\w]*/i, '').replace(/^SPECIAL SUPPLEMENT\s*[^\w]*/i, '')
  .replace(/\s*\(.*?\)\s*/g, '').toLowerCase()
  .replace(/\b\w/g, c => c.toUpperCase());

function Timer({local, length, seconds}) {
  const remain = local === length - 1 ? 0 : Math.ceil((length - local) / 30);
  const progress = local / (length - 1);
  return <div className={'timer ' + (remain <= 3 ? 'urgent' : '')}>
    <div className="timer-label">Think time</div>
    <div className="watch">
      <Img src={watchImage(local)}/>
      <div className="needle" style={{transform: 'rotate(' + (progress * 360) + 'deg)'}}/>
    </div>
    <strong className="timer-value">00:{String(remain).padStart(2, '0')}</strong>
    <div className="timer-track"><div style={{transform: 'scaleX(' + (1 - progress) + ')'}}/></div>
    <div className="time-total">{seconds} seconds</div>
  </div>;
}

function Captions({words, frame}) {
  const sec = frame / 30;
  const index = words.findIndex(w => sec >= w.start && sec < w.end);
  if (index < 0) return null;
  const segment = words[index].segment;
  const first = words.findIndex(w => w.segment === segment);
  const offset = first + Math.floor((index - first) / 7) * 7;
  return <div className="captions">{words.slice(offset, offset + 7).filter(w => w.segment === segment)
    .map((w, i) => <span key={i} className={offset + i === index ? 'active-word' : ''}>{w.text}{' '}</span>)}</div>;
}

const Lesson = ({edition, items, scenes, words = [], thumbnail = false}) => {
  const frame = useCurrentFrame();
  const scene = scenes.find(s => frame >= s.start && frame < s.start + s.length) || scenes[0];
  const item = items[scene.item];
  const title = thumbnail || scene.kind === 'intro' || scene.kind === 'outro';
  const local = frame - scene.start;
  const opening = thumbnail ? 1 : settle(local, 20);
  const reveal = scene.kind === 'reveal';
  return <AbsoluteFill className={'screen state-' + scene.kind}>
    <header><Brand/><div className="edition"><span>Daily edition</span>{edition}</div></header>
    <div className="rundown">{items.map((q, i) =>
      <i key={q.question_id} className={i === scene.item ? 'here' : i < (scene.item ?? 0) ? 'done' : ''}/>)}</div>
    {title ? <main className="title">
      <div className="plate" style={{transform:'translateX(' + ((1 - opening) * 90) + 'px)'}}>
        <span className="plate-index">{String(items.length).padStart(2, '0')}</span>
        <Img className="hero-watch" src={watchImage(thumbnail ? 8 : frame)}/>
        <span className="plate-copy">UPSC / OPSC<br/>Prelims practice</span>
      </div>
      <div className="opening" style={{transform:'translateY(' + ((1 - opening) * 24) + 'px)', opacity:0.75+opening*0.25}}>
        <div className="chapter-tag">Daily quiz</div>
        <h1>{scene.kind === 'outro' ? 'See you next edition.' : <>Current<br/>affairs.</>}</h1>
        <div className="language">English questions <i/> Odia explanations</div>
      </div>
    </main> : <main className="lesson">
      <div className="metadata"><span className="chapter-tag">{displayCategory(item)}</span>
        <span className="counter">{String(scene.item + 1).padStart(2,'0')} <small>/ {String(items.length).padStart(2,'0')}</small></span>
      </div>
      {scene.kind === 'explanation' ? <section className="explanation">
        <div className="lesson-line" style={{transform:'scaleX(' + settle(local, 12) + ')'}}/>
        <div className="explanation-marker">Exam pointers{scene.pages > 1 && ' / ' + scene.page + ' of ' + scene.pages}</div>
        <div className="answer-text">{item.answer_en}</div>
        <p style={{opacity:0.75 + 0.25 * settle(local)}}>{scene.text}</p>
      </section> : <div className="quiz-grid">
        <section>
          <h2 className={item.question_en.length > 155 ? 'long-question' : ''}>{item.question_en}</h2>
          <div className="options">{'ABCD'.split('').map((letter, i) => {
            const ready = scene.kind === 'question' ? settle(local - i * 3, 9) : 1;
            return <div className={'option ' + (reveal && item.correct_option === letter ? 'correct' : '')}
              style={{transform:'translateX(' + ((1 - ready) * 13) + 'px)', opacity:0.72+ready*0.28}}
              key={letter}><b>{letter}</b><span>{item.options[letter]}</span></div>;
          })}</div>
        </section>
        <aside>
          {scene.kind === 'wait' ? <Timer local={local} length={scene.length} seconds={scene.seconds}/>
            : reveal ? <div className="reveal">
              <div className="reveal-word">Correct answer</div>
              <div className="answer-letter">{item.correct_option}</div>
              <div className="reveal-bar" style={{transform:'scaleX(' + settle(local, 11) + ')'}}/>
            </div> : <div className="prompt-mark" aria-hidden="true">?</div>}
        </aside>
      </div>}
    </main>}
    {!thumbnail && <Captions words={words} frame={frame}/>}
  </AbsoluteFill>;
};

const sample = {edition: '2026-11-19', items: [], scenes: [{kind: 'intro', start: 0, length: 1}], frames: 1};

function Root() {
  return <>
    <Composition id="Watch" component={Watch3D} width={192} height={192} fps={30} durationInFrames={24}/>
    <Composition id="TeachingAsset" component={TeachingAsset} width={352} height={240} fps={30}
      durationInFrames={16} defaultProps={{variant:'distance'}}/>
    <Composition id="TeachingEpisode" component={TeachingEpisode} width={1280} height={720} fps={30}
      durationInFrames={1} defaultProps={sample} calculateMetadata={({props})=>({durationInFrames:props.frames})}/>
    <Composition id="V3Asset" component={V3Asset} width={800} height={720} fps={30}
      durationInFrames={16} defaultProps={{recipe:[], index:0}}/>
    <Composition id="V3Episode" component={V3Episode} width={1280} height={720} fps={30}
      durationInFrames={1} defaultProps={sample} calculateMetadata={({props})=>({durationInFrames:props.frames})}/>
    <Composition id="Lesson" component={Lesson} width={1280} height={720} fps={30} durationInFrames={1}
      defaultProps={sample} calculateMetadata={({props}) => ({durationInFrames: props.frames})}/>
  </>;
}

registerRoot(Root);
