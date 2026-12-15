import {describe,it,expect} from 'vitest';
import {renderToStaticMarkup} from 'react-dom/server';
import {Badge,Message,Empty} from '../src/components/ui';
describe('shared UI components',()=>{it('renders an accessible error and escapes untrusted strings',()=>{const s=renderToStaticMarkup(<Message error={'<script>bad</script>'}/>);expect(s).toContain('role="alert"');expect(s).toContain('&lt;script&gt;');expect(s).not.toContain('<script>');});it('shows status text and meaningful style',()=>{const s=renderToStaticMarkup(<Badge>running</Badge>);expect(s).toContain('running');expect(s).toContain('green');});it('renders an empty-state explanation',()=>expect(renderToStaticMarkup(<Empty text="No workloads"/>)).toContain('No workloads'));});
