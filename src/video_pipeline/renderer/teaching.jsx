import React, {useLayoutEffect, useRef} from 'react';
import {AbsoluteFill, Easing, Img, interpolate, staticFile, useCurrentFrame} from 'remotion';
import * as THREE from 'three';
import './teaching.css';

const map = {
  distance:'Distance marker', timeline:'Sequence', process:'How it works', comparison:'Compare',
  location:'Place in focus', institution:'Institution', poultry:'Poultry protection',
};
export const assetFor = (scene, items) => {
  const template = scene.cue?.template;
  return template === 'institution' && /vaccine/i.test(items[scene.item]?.headline || '') ? 'poultry' : template;
};
const animate = (frame, length=18) => interpolate(frame,[0,length],[0,1],
  {extrapolateLeft:'clamp',extrapolateRight:'clamp',easing:Easing.out(Easing.cubic)});

export function TeachingAsset({variant}) {
  const frame = useCurrentFrame();
  const canvas = useRef(null);
  const world = useRef(null);
  useLayoutEffect(() => {
    const renderer = new THREE.WebGLRenderer({canvas:canvas.current,alpha:true,antialias:true,preserveDrawingBuffer:true});
    renderer.setSize(352,240,false);
    const scene = new THREE.Scene();
    scene.add(new THREE.AmbientLight('#d8e7ea',2));
    const light = new THREE.DirectionalLight('#ffe1a1',3);
    light.position.set(-2,4,5);
    scene.add(light);
    const camera = new THREE.PerspectiveCamera(32,352/240,.1,50);
    camera.position.set(0,1.1,7);
    camera.lookAt(0,0,0);
    const group = new THREE.Group();
    scene.add(group);
    const gold = new THREE.MeshStandardMaterial({color:0xe8aa27,roughness:.32,metalness:.35});
    const teal = new THREE.MeshStandardMaterial({color:0x298578,roughness:.47,metalness:.12});
    const stone = new THREE.MeshStandardMaterial({color:0x626c80,roughness:.65});
    const mesh = (geometry, material, x=0,y=0,z=0) => {
      const object = new THREE.Mesh(geometry,material);
      object.position.set(x,y,z);
      group.add(object);
      return object;
    };
    const box = (w,h,d,material,x=0,y=0,z=0) => mesh(new THREE.BoxGeometry(w,h,d),material,x,y,z);
    const disc = (r,material,x=0,y=0,z=0) =>
      mesh(new THREE.CylinderGeometry(r,r,.12,36),material,x,y,z);
    let pulse;
    if (variant === 'distance') {
      box(4.15,.075,.19,stone,-.12,-.61,.35);
      for (let i=0;i<9;i++) box(.025,i%2===0?.19:.10,.13,stone,-2+i*.47,-.51,.35);
      mesh(new THREE.SphereGeometry(.26,36,22),teal,-1.98,-.28,.38);
      pulse = mesh(new THREE.SphereGeometry(.085,24,16),gold,-1.35,-.59,.52);
      const dish = mesh(new THREE.SphereGeometry(.52,40,24,0,Math.PI*2,0,Math.PI*.36),gold,1.46,.49,.32);
      dish.rotation.z = -.55;
      box(.4,.11,.21,stone,1.28,.34,.1);
      box(1.12,.035,.07,teal,1.15,.23,.2).rotation.z = -.35;
    } else if (variant === 'poultry') {
      const shield = new THREE.Shape();
      shield.moveTo(-.70,.61);shield.lineTo(.70,.61);shield.lineTo(.57,-.19);
      shield.quadraticCurveTo(.34,-.73,0,-.91);
      shield.quadraticCurveTo(-.59,-.64,-.61,-.16);shield.closePath();
      mesh(new THREE.ExtrudeGeometry(shield,{depth:.12,bevelEnabled:true,bevelThickness:.046,bevelSize:.045}),gold,.73,0,0);
      mesh(new THREE.SphereGeometry(.43,36,24),teal,-.78,-.18,.28).scale.set(1.48,.89,.78);
      mesh(new THREE.SphereGeometry(.23,32,20),teal,-.48,.22,.30);
      mesh(new THREE.ConeGeometry(.12,.29,24),gold,-.22,.25,.31).rotation.z=-Math.PI/2;
      box(.055,.32,.06,stone,-.86,-.59,.28);
      box(.055,.30,.06,stone,-.59,-.59,.28);
    } else if (variant === 'location') {
      box(3.7,.08,1.8,teal,0,-.50);
      for (let i=0;i<5;i++) box(3.5,.018,.018,stone,0,-.449,-.7+i*.35);
      for (let i=0;i<8;i++) box(.02,.018,1.55,stone,-1.6+i*.45,-.449,0);
      mesh(new THREE.ConeGeometry(.29,.72,30),gold,0,.02,0).rotation.z=Math.PI;
      mesh(new THREE.SphereGeometry(.31,32,24),gold,0,.35,0);
    } else if (variant === 'institution') {
      box(2.25,.16,1.15,stone,0,-.62,0);
      for (let i=-1;i<=1;i++) mesh(new THREE.CylinderGeometry(.14,.16,1.04,24),teal,i*.61,0,0);
      mesh(new THREE.CylinderGeometry(.72,.72,.22,3),gold,0,.65).scale.set(1.85,1,.85);
    } else if (variant === 'comparison') {
      box(3.5,.12,1,stone,0,-.64);
      box(.65,.85,.66,teal,-.71,-.21);
      box(.65,1.37,.66,gold,.71,.05);
    } else {
      box(3.5,.08,.18,stone,0,-.28,.2);
      for (let i=-1;i<=1;i++) disc(variant === 'process'?.37:.23,i===0?gold:teal,i*1.3,-.28,.2).rotation.x=Math.PI/2;
      if (variant === 'process') for (let i of [-.67,.67]) mesh(new THREE.ConeGeometry(.11,.25,16),stone,i,-.28,.23).rotation.z=-Math.PI/2;
    }
    world.current = {renderer, scene, camera, group, pulse};
    return () => {
      scene.traverse(o=>o.geometry?.dispose());
      for(const material of [gold,teal,stone]) material.dispose();
      renderer.dispose();
      world.current = null;
    };
  },[variant]);
  useLayoutEffect(() => {
    const {renderer,scene,camera,group,pulse} = world.current;
    const progress = Math.min(1,frame / 15);
    group.rotation.y = -.24 + .38*progress;
    if(pulse) pulse.position.x = -1.7 + 3.0*progress;
    renderer.render(scene,camera);
  },[frame,variant]);
  return <canvas width={352} height={240} ref={canvas}/>;
}

function Annotation({progress,shape='line'}) {
  const path = shape === 'box' ? 'M2 16 Q1 3 12 3 L95 3 Q99 3 99 9 L99 20 Q97 24 89 24 L6 24 Q2 23 2 16'
    : 'M1 12 Q32 8 62 12 Q86 14 99 10';
  return <svg className={'tg-ink tg-ink-'+shape} viewBox={shape==='box'?'0 0 100 27':'0 0 100 22'}
    preserveAspectRatio="none" aria-hidden="true"><path d={path} strokeWidth={shape==='box'?2:3}
      pathLength="1" fill="none" stroke="currentColor" strokeLinecap="round"
      strokeDasharray="1" strokeDashoffset={1-progress} vectorEffect="non-scaling-stroke"/></svg>;
}

function ReadStem({stem, scene, frame}) {
  const seconds = frame / 30;
  const active = scene.spoken_spans?.find(w=>seconds >= w.start && seconds < w.end);
  const focus = scene.kind==='question' && active;
  let index=-1;
  return <h2 className={stem.length>155?'long-question':''}>{stem.split(/(\s+)/).map((token,i)=>{
    if(/[\p{L}\p{N}\p{M}]/u.test(token)) index++;
    const marked = focus && !/^\s+$/.test(token) && index>=active.first && index<=active.last;
    return marked ? <span key={i} className="tg-reading">{token}<Annotation
      progress={animate(Math.max(0,frame-Math.ceil(active.start*30)), Math.max(1,Math.min(11,(active.end-active.start)*30)))}/></span>
      : <React.Fragment key={i}>{token}</React.Fragment>;
  })}</h2>;
}

function Captions({spans, frame}) {
  const idx = spans?.findIndex(w=>frame/30 >= w.start && frame/30 < w.end) ?? -1;
  if(idx < 0) return null;
  const first = Math.floor(idx/6)*6;
  return <div className="captions">{spans.slice(first,first+6).map((word,i)=>
    <span key={i} className={first+i===idx?'active-word':''}>{word.text}{' '}</span>)}</div>;
}

export function TeachingEpisode({edition,items,scenes,thumbnail=false}) {
  const frame = useCurrentFrame();
  const scene = scenes.find(s=>frame>=s.start && frame<s.start+s.length) || scenes[0];
  const item = items[scene.item];
  const local = frame-scene.start;
  const phase = Math.floor(local/180);
  const movement = thumbnail ? 1 : animate(local%180);
  const cue = scene.cue || {};
  const key = assetFor(scene,items);
  const photo = scene.kind==='explanation' && cue.image && /^approved-[a-f0-9]{24}\.(jpg|png)$/.test(cue.image.file);
  const image = photo ? <Img className="tg-model tg-photo" src={staticFile('teaching-images/'+cue.image.file)}/>
    : map[key] && <Img className="tg-model"
    src={staticFile('teaching/'+key+'/'+Math.min(15,Math.floor(movement*16))+'.png')}/>;
  const board = ['explanation','teaser','recall','bridge'].includes(scene.kind);
  const timer = scene.kind==='wait';
  const cueRole = scene.kind === 'paraphrase' ? 'Odia rephrasing' : scene.kind === 'think' ? 'Your turn' : 'On the board';
  const cueMark = scene.kind === 'paraphrase' ? 'ଓଡ଼ିଆ' : scene.kind === 'think' ? 'A–D' : (phase%2===0?'?':'A–D');
  const reveal = scene.kind === 'reveal' && (scene.reveal_at == null || frame >= scene.reveal_at);
  const revealInk = scene.reveal_at != null ? animate(frame - scene.reveal_at,20) : 0;
  const quiz = item && !board && !thumbnail;
  const remaining = local >= scene.length-1 ? 0 : Math.ceil((scene.length-local)/30);
  const progress = scene.length<2 ? 1 : local/(scene.length-1);
  return <AbsoluteFill className="screen tg-screen">
    <header><div className="brand"><b>SP</b><span>SwayamPrep<span className="site">.in</span></span></div>
      <div className="edition"><span>Daily edition</span>{edition}</div></header>
    <div className="rundown">{items.map((it,i)=><i key={it.question_id}
      className={i===scene.item?'here':i<(scene.item??0)?'done':''}/>)}</div>
    {quiz ? <main className="tg-quiz">
      <div className="tg-meta"><span>{item.category.replace(/^CHAPTER\s+\d+\s*[^\w]*/i,'')}</span>
        <b>{String(scene.item+1).padStart(2,'0')} / {String(items.length).padStart(2,'0')}</b></div>
      <div className="quiz-grid"><section><ReadStem stem={item.question_en} scene={scene} frame={frame}/>
        <div className="options">{'ABCD'.split('').map(letter=><div key={letter}
          className={'option '+(reveal && item.correct_option===letter?'correct':'')}>
          <b>{letter}</b><span>{item.options[letter]}</span>
          {reveal && revealInk>0 && item.correct_option===letter && <Annotation shape="box" progress={revealInk}/>}
        </div>)}</div></section>
        <aside className={timer?'tg-timer':''}>
          {timer ? <><span>Think time</span><div className="tg-clock">
            <Img src={staticFile('watch/'+String(Math.floor(local/2)%24).padStart(2,'0')+'.png')}/>
            <i style={{transform:'rotate('+360*progress+'deg)'}}/></div>
            <strong>00:{String(remaining).padStart(2,'0')}</strong>
            <div className="tg-timerline" style={{transform:'scaleX('+ (1-progress) +')'}}/></>
          : reveal ? <div className="tg-answered"><span>{phase%2?'Keep this answer':'Correct answer'}</span><strong>{item.correct_option}</strong>
            {revealInk>0 && <Annotation progress={revealInk}/>}</div>
          : <div className={'tg-current tg-current-'+scene.kind}><span>{cueRole}</span><b>{cueMark}</b></div>}
        </aside>
      </div>
    </main> : board && !thumbnail ? <main className="tg-board">
      <article className={phase%2?'tg-shift':''}>
        <div className="tg-board-label">{cue.group || (scene.kind==='recall'?'Quick revision':cue.label)}</div>
        <h2>{scene.kind==='teaser'?item.category.replace(/^CHAPTER\s+\d+\s*[^\w]*/i,''):cue.label}</h2>
        <div className="tg-board-rule"><Annotation progress={movement}/></div>
        {scene.kind==='explanation' && <div className="tg-source-points">
          {scene.cue.group && <span>{scene.cue.group==='Remember'?'Revision note':'Digest notes'}</span>}
          <div>{phase%2 && cue.supplement ? cue.supplement : item.headline}</div>
        </div>}
      </article>
      <aside className="tg-visual" style={{'--shift': phase%2===0?'0px':'-18px'}}>
        {image || <span className="tg-abstract">{String(scene.item+1).padStart(2,'0')}</span>}
        {scene.kind==='teaser' ? null : <span>{photo?cue.image.attribution:
          key==='distance'?'Illustration · Not to scale':map[key]||'SwayamPrep'}</span>}
      </aside>
    </main> : <main className={'tg-cover '+(phase%2?'tg-cover-focus':'')}>
      <div className="tg-cover-copy"><div>{thumbnail?'UPSC / OPSC':cue.label}</div>
        <h1>{scene.kind==='outro'?'See you next time.':scene.kind==='homework'?'Your turn.':<>Current<br/>affairs.</>}</h1>
        <p>English questions · Odia explanations</p>
      </div>
      <div className="tg-cover-count">{String(items.length).padStart(2,'0')}
        <span>{phase%2?'Prelims revision':'MCQs in this edition'}</span></div>
    </main>}
    {!thumbnail && scene.kind!=='question' && <Captions spans={scene.spoken_spans} frame={frame}/>}
  </AbsoluteFill>;
}
