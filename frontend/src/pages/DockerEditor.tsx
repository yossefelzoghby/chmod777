import {useEffect,useState} from 'react';
import Editor,{loader} from '@monaco-editor/react';
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api';
import 'monaco-editor/esm/vs/basic-languages/dockerfile/dockerfile.contribution';
import EditorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker';
(globalThis as typeof globalThis & {MonacoEnvironment?:unknown}).MonacoEnvironment={getWorker:()=>new EditorWorker()};loader.config({monaco});
export default function DockerEditor({value,onChange}:{value:string;onChange:(value:string)=>void}){
 const [dark,setDark]=useState(document.documentElement.classList.contains('dark'));
 useEffect(()=>{const o=new MutationObserver(()=>setDark(document.documentElement.classList.contains('dark')));o.observe(document.documentElement,{attributes:true,attributeFilter:['class']});return()=>o.disconnect();},[]);
 return <Editor height="350px" language="dockerfile" theme={dark?'vs-dark':'vs'} value={value} onChange={v=>onChange(v||'')} options={{minimap:{enabled:false},fontSize:13,automaticLayout:true,scrollBeyondLastLine:false,ariaLabel:'Dockerfile content'}}/>;
}
