import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {fileURLToPath} from 'node:url';
import {bundle} from '@remotion/bundler';
import {openBrowser, renderFrames, renderStill, selectComposition} from '@remotion/renderer';

const [input, output, thumbnail] = process.argv.slice(2);
const base = path.dirname(fileURLToPath(import.meta.url));
const timeline = JSON.parse(await fs.readFile(input, 'utf8'));
const assetVersion = createHash('sha256').update(await fs.readFile(path.join(base, 'index.jsx')))
  .update(await fs.readFile(path.join(base, 'teaching.jsx'))).digest('hex').slice(0, 10);
const isTeaching = timeline.version === 2;
const isV3 = timeline.version === 3;
const compositionId = isV3 ? 'V3Episode' : isTeaching ? 'TeachingEpisode' : 'Lesson';
const cache = path.join(base, '.baked-watch', assetVersion);
const bundleDir = await fs.mkdtemp(path.join(os.tmpdir(), 'sp-bundle-'));
const options = {browserExecutable:process.env.VIDEO_CHROME || null,
  chromiumOptions: {gl: 'swiftshader'}, logLevel: 'error'};
const command = promisify(execFile);
function visualChanges() {
  const changes = new Set([0, timeline.frames - 1]);
  for (const scene of timeline.scenes) {
    const animated = scene.kind === 'wait' || (!isTeaching && !isV3 && (scene.kind === 'intro' || scene.kind === 'outro'));
    if (isV3 && scene.kind === 'explanation') {
      changes.add(scene.start);
      for (let i = 0; i < scene.length; i += 15) changes.add(scene.start + i);
      for (let f = scene.bullet_at; f < Math.min(scene.bullet_at+39, scene.start+scene.length); f+=2) changes.add(f);
      continue;
    }
    for (const start of scene.visual_changes || [scene.start]) {
      const count = animated ? scene.start + scene.length - start : Math.min(scene.start + scene.length - start, 21);
      if (isV3 && !animated && !['intro','outro'].includes(scene.kind)) {
        if (start >= 0 && start < timeline.frames) changes.add(start);
        continue;
      }
      for (let offset = 0; offset < count; offset++) changes.add(start + offset);
    }
  }
  if (isV3) for (let f=0;f<Math.min(153,timeline.frames);f+=2) changes.add(f);
  const visibleWords = isV3 ? timeline.scenes.filter(s=>s.kind==='question').flatMap(s=>s.spoken_spans) : timeline.words;
  for (const word of visibleWords) {
    for (const time of [word.start, word.end]) {
      const frame = Math.ceil(time * timeline.fps - 1e-9);
      if (frame >= 0 && frame < timeline.frames) changes.add(frame);
    }
  }
  for (const scene of timeline.scenes.filter(s=>(isTeaching || isV3) && s.kind==='question')) {
    for (const w of scene.spoken_spans ?? []) {
      const from = Math.ceil(w.start * timeline.fps - 1e-9);
      const limit = Math.min(from+11, Math.ceil(w.end*timeline.fps), scene.start+scene.length);
      for(let frame=from;frame<limit;frame++) changes.add(frame);
    }
  }
  for (const scene of timeline.scenes.filter(s=>(isTeaching || isV3) && Number.isInteger(s.reveal_at))) {
    for(let frame=scene.reveal_at;frame<Math.min(scene.reveal_at+21,scene.start+scene.length);frame++)
      changes.add(frame);
  }
  return [...changes].sort((a, b) => a - b);
}
let browser;
try {
  await bundle({entryPoint: path.join(base, 'index.jsx'), outDir: bundleDir,
    publicDir: path.join(base, 'public'), enableCaching:false, onProgress: () => {}});
  browser = await openBrowser('chrome', options);
  const rendering = {...options, puppeteerInstance:browser};
  await fs.mkdir(cache, {recursive:true});
  if (!isV3) {
  const watch = await selectComposition({serveUrl: bundleDir, id:'Watch', ...rendering});
  const frames = path.join(bundleDir, 'public', 'watch');
  await fs.mkdir(frames, {recursive:true});
  for (let frame = 0; frame < 24; frame++) {
    const name = String(frame).padStart(2, '0') + '.png';
    const saved = path.join(cache, name);
    try {
      await fs.access(saved);
    } catch {
      await renderStill({serveUrl: bundleDir, composition: watch, frame,
        imageFormat:'png', output:saved, ...rendering});
    }
    await fs.copyFile(saved, path.join(frames, name));
  }
  }
  if (isV3) {
    const code = await fs.readFile(path.join(base, 'v3.jsx'));
    for (const [index, item] of timeline.items.entries()) {
      const recipe = timeline.backgrounds?.[item.question_id];
      if (!recipe?.length) continue;
      const props = {recipe, index};
      const hash = createHash('sha256').update(code).update(JSON.stringify(props)).digest('hex').slice(0,20);
      const baked = path.join(base, '.baked-watch', 'v3', hash);
      const target = path.join(bundleDir, 'public', 'v3-backgrounds', String(index));
      await fs.mkdir(baked, {recursive:true});
      await fs.mkdir(target, {recursive:true});
      const composition = await selectComposition({serveUrl:bundleDir,id:'V3Asset',inputProps:props,...rendering});
      for(let frame=0;frame<16;frame++) {
        const name = frame+'.png';
        const saved = path.join(baked, name);
        try {await fs.access(saved);}
        catch {await renderStill({serveUrl:bundleDir,composition,inputProps:props,frame,
          imageFormat:'png',output:saved,...rendering});}
        await fs.copyFile(saved,path.join(target,name));
      }
    }
  }
  if (isTeaching) {
    const imageTarget = path.join(bundleDir,'public','teaching-images');
    await fs.mkdir(imageTarget,{recursive:true});
    for (const scene of timeline.scenes) {
      const image=scene.cue?.image;
      if (image && /^approved-[a-f0-9]{24}\.(jpg|png)$/.test(image.file))
        await fs.copyFile(path.join(path.dirname(input),image.file),path.join(imageTarget,image.file));
    }
    const variants = new Set(timeline.scenes.map(s => {
      const name = s.cue?.template;
      return name === 'institution' && /vaccine/i.test(timeline.items[s.item]?.headline || '') ? 'poultry' : name;
    }).filter(name=>['distance','timeline','process','comparison','location','institution','poultry'].includes(name)));
    for (const variant of variants) {
      const baked=path.join(cache,variant), target=path.join(bundleDir,'public','teaching',variant);
      await fs.mkdir(baked,{recursive:true});
      await fs.mkdir(target,{recursive:true});
      const composition=await selectComposition({serveUrl:bundleDir,id:'TeachingAsset',inputProps:{variant},...rendering});
      for(let frame=0;frame<16;frame++){
        const name=frame+'.png', saved=path.join(baked,name);
        try {await fs.access(saved);}
        catch {await renderStill({serveUrl:bundleDir,composition,inputProps:{variant},frame,
          imageFormat:'png',output:saved,...rendering});}
        await fs.copyFile(saved,path.join(target,name));
      }
    }
  }
  const poster = {...timeline, thumbnail:true};
  const posterComposition = await selectComposition({serveUrl:bundleDir, id:compositionId, inputProps:poster, ...rendering});
  await renderStill({serveUrl:bundleDir, composition:posterComposition, inputProps:poster,
    frame:Math.min(22,timeline.frames - 1), imageFormat:'jpeg', output:thumbnail, ...rendering});
  if (output !== '--still-only') {
  const composition = await selectComposition({serveUrl: bundleDir, id:compositionId, inputProps:timeline, ...rendering});
  const changes = visualChanges();
  console.log(JSON.stringify({event:'render_frames', captured:changes.length, duration_frames:timeline.frames}));
  const sequence = path.join(bundleDir, 'captures');
  await fs.mkdir(sequence);
  const jpegName = (frame) => frame + '.jpg';
  await renderFrames({serveUrl:bundleDir, composition, frames:changes, inputProps:timeline,
    imageFormat:'jpeg', jpegQuality:92, muted:true, concurrency:2, outputDir:null,
    onStart: () => {}, onFrameUpdate: () => {},
    onFrameBuffer: (buffer, frame) => fs.writeFile(path.join(sequence, jpegName(frame)), buffer),
    ...rendering});
  const list = ['ffconcat version 1.0'];
  for (const [index, frame] of changes.entries()) {
    const following = changes[index+1] ?? timeline.frames;
    list.push('file ' + jpegName(frame), 'option framerate ' + timeline.fps,
      'duration ' + ((following-frame) / timeline.fps).toFixed(8));
  }
  list.push('file ' + jpegName(changes.at(-1)), 'option framerate ' + timeline.fps);
  const concat = path.join(sequence, 'sequence.txt');
  await fs.writeFile(concat, list.join('\n') + '\n');
  await command('ffmpeg', ['-y','-loglevel','error','-f','concat','-safe','0','-i',concat,
    '-vf','fps=' + timeline.fps,'-frames:v',String(timeline.frames),'-c:v','libx264',
    '-preset','veryfast','-pix_fmt','yuv420p','-crf','21','-an',output]);
  }
} finally {
  if (browser) await browser.close({silent:true});
  await fs.rm(bundleDir, {recursive:true, force:true});
}
