// All communication with the backend is here. The demo never creates real VMs.
export const DEMO = import.meta.env?.DEV === true && import.meta.env.MODE !== 'api';
let csrf = '', revision = 0;
export function clearSession() { csrf = ''; revision++; }
export function setSession(token: string) { csrf = token; revision++; }
export async function request(path: string, method = 'GET', body?: unknown): Promise<any> {
    const before = revision;
    if (!path.startsWith('/') || path.startsWith('//'))
        throw Error('Invalid API path');
    if (DEMO)
        return structuredClone(demo(path, method, body));
    const res = await fetch('/api/v1' + path, {
        method, credentials: 'same-origin', redirect: 'error', cache: 'no-store',
        headers: { Accept: 'application/json', ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...(csrf && method !== 'GET' ? { 'X-CSRF-Token': csrf } : {}) },
        body: body === undefined ? undefined : JSON.stringify(body)
    });
    const data = await res.json().catch(() => null);
    if (before !== revision)
        throw Error('Account changed.');
    if (res.status === 401 && !path.startsWith('/auth/'))
        window.dispatchEvent(new Event('session-ended'));
    if (!res.ok)
        throw Error(data?.error?.message || `Request failed (${res.status})`);
    if (!data || !('data' in data))
        throw Error('Unexpected API response');
    return data.data;
}
// Small in-memory mock for independent frontend demonstrations.
const id = () => crypto.randomUUID();
const now = () => new Date().toISOString();
const quota = { cpu: 16, ram_mib: 32768, disk_gib: 500, resources: 12 };
const makeUser = (username: string, role = 'user', balance = 1000) => ({ user_id: id(), username, email: username + '@example.test', role, balance, status: 'active', quota: { ...quota }, last_login: '' });
const users = [makeUser('alice', 'user', 940), makeUser('bob', 'user', 12), makeUser('admin', 'admin')];
const catalog = [
    ['freebsd', 'FreeBSD'], ['arch', 'Arch Linux'], ['ubuntu', 'Ubuntu'], ['mint', 'Linux Mint'], ['fedora', 'Fedora'], ['debian', 'Debian'], ['bedrock', 'Bedrock Linux'], ['centos', 'CentOS Stream'], ['rocky', 'Rocky Linux'], ['win10', 'Windows 10'], ['win11', 'Windows 11'], ['winserver', 'Windows Server 2022 Desktop Experience'], ['wincore', 'Windows Server 2022 Core']
].map(([id, name]) => ({ id, name, available: !['win10', 'bedrock'].includes(id), support: id === 'win10' ? 'Legacy OS' : id === 'bedrock' ? 'Template unavailable' : 'Available (demo)', ssh: !['win10', 'win11', 'winserver'].includes(id), vnc: true }));
const pricing = { version: 'demo-v1', vm: { cpu: 2, ram: 1, disk: .05 }, container: { cpu: 1, ram: .5, disk: .02 } };
export function estimate(kind: 'vm' | 'container', cpu: number, ram_mib: number, disk_gib: number) {
    const p = pricing[kind];
    return cpu * p.cpu + ram_mib / 1024 * p.ram + disk_gib * p.disk;
}
const resource = (kind: 'vm' | 'container', name: string, cpu: number, ram_mib: number, disk_gib: number, state = 'stopped') => ({ resource_id: id(), kind, name, cpu, ram_mib, disk_gib, state, os_id: kind === 'vm' ? 'ubuntu' : '', image: kind === 'container' ? 'nginx:alpine' : '', network: 'private-default', private_ip: state === 'running' ? '10.40.0.12' : '', created_at: now(), runtime_seconds: 0, cost: 0, rate: state === 'running' ? estimate(kind, cpu, ram_mib, disk_gib) : disk_gib * pricing[kind].disk });
const image = (name = 'nginx', tag = 'alpine') => ({ image_id: id(), name, tag, digest: 'demo-' + id(), scan: 'Not scanned (demo)', created_at: now() });
const makeData = () => ({ resources: [] as ReturnType<typeof resource>[], images: [image()], files: [] as any[], jobs: [] as any[], activity: [] as any[], sessions: [] as any[], usage: [] as any[], transactions: [] as any[] });
const stores = new Map(users.map(u => [u.user_id, makeData()]));
const alice = stores.get(users[0].user_id)!;
alice.resources.push(resource('vm', 'ubuntu-dev', 4, 8192, 80, 'running'), resource('vm', 'test-server', 2, 2048, 20), resource('container', 'web-server', 1, 512, 2, 'running'));
alice.resources[0].cost = 60;
alice.resources[0].runtime_seconds = 10800;
alice.usage.push({ resource_name: 'ubuntu-dev', event_type: 'running', billable_seconds: 10800, cost: 60, occurred_at: now() });
let current = '', challenge = '', maintenance = false;
const account = (u: typeof users[number]) => ({ user: u, csrf_token: 'demo-csrf', expires_at: new Date(Date.now() + 3600000).toISOString() });
const audit: any[] = [];
function demo(path: string, method = 'GET', b: any = {}): any {
    const url = new URL(path, 'http://demo.invalid'), [section, rid, operation, action, targetAction] = url.pathname.split('/').slice(1);
    const get = method === 'GET';
    if (path === '/auth/login' && method === 'POST') {
        current = '';
        challenge = '';
        const u = users.find(x => x.username === b.username && x.status === 'active');
        if (!u || b.password !== 'DemoCloud!2026' || !['alice', 'bob', 'admin'].includes(u.username))
            throw Error('Invalid login or unavailable demo account.');
        if (u.role === 'admin') {
            challenge = id();
            return { mfa_required: true, challenge_id: challenge };
        }
        current = u.user_id;
        u.last_login = now();
        return { account: account(u) };
    }
    if (path === '/auth/mfa' && method === 'POST') {
        if (!challenge || b.challenge_id !== challenge || b.code !== '123456')
            throw Error('Invalid verification code.');
        challenge = '';
        current = users[2].user_id;
        return { account: account(users[2]) };
    }
    const u = users.find(x => x.user_id === current && x.status === 'active');
    if (!u)
        throw Error('Please sign in.');
    const t = stores.get(u.user_id)!;
    const job = (name: string) => { const j = { job_id: id(), name, state: 'succeeded', progress: 100, created_at: now() }; t.jobs.unshift(j); t.activity.unshift({ event_id: id(), actor: u.username, action: name, result: 'succeeded', occurred_at: now() }); return { job_id: j.job_id }; };
    if (path === '/auth/session' && get)
        return account(u);
    if (path === '/auth/logout' && !get) {
        t.sessions.forEach(s => s.state = 'ended');
        current = '';
        challenge = '';
        return {};
    }
    if (path === '/os-catalog')
        return catalog;
    if (path === '/pricing')
        return pricing;
    if (path === '/pricing/estimate' && !get) {
        if (!['vm', 'container'].includes(b.kind) || ![b.cpu, b.ram_mib, b.disk_gib].every(v => Number.isFinite(v) && v > 0))
            throw Error('Invalid allocation.');
        const hourly = estimate(b.kind, b.cpu, b.ram_mib, b.disk_gib);
        return { hourly, daily: hourly * 24, monthly: hourly * 720, balance: u.balance };
    }
    if (path === '/wallet')
        return { balance: u.balance, received: 1000 + t.transactions.reduce((s, x) => s + Math.max(0, x.amount), 0), spent: (u.username === 'alice' ? 60 : u.username === 'bob' ? 988 : 0) + t.transactions.reduce((s, x) => s + Math.max(0, -x.amount), 0), transactions: t.transactions };
    if (path === '/overview')
        return { wallet: { balance: u.balance }, vms: t.resources.filter(r => r.kind === 'vm'), containers: t.resources.filter(r => r.kind === 'container'), estimated_hourly: t.resources.reduce((s, r) => s + r.rate, 0), quota: u.quota, activity: t.activity };
    if (path === '/usage')
        return t.usage;
    if (path === '/activity')
        return t.activity;
    if (path === '/jobs')
        return t.jobs;
    if (path === '/networks')
        return [{ network_id: 'private-default', name: 'Private network', cidr: '10.40.0.0/24', status: 'available' }];
    if (path === '/metrics')
        return []; // No fake live measurements.
    if (path === '/sessions')
        return t.sessions;
    if (section === 'sessions' && operation === 'terminate' && !get) {
        const s = t.sessions.find(s => s.session_id === rid);
        if (!s)
            throw Error('Session not found');
        s.state = 'ended';
        return {};
    }
    if (section === 'vms' || section === 'containers') {
        const kind = section === 'vms' ? 'vm' : 'container';
        const owned = t.resources.filter(r => r.kind === kind);
        if (!rid && get)
            return owned;
        if (!rid && method === 'POST') {
            const cpu = kind === 'vm' ? b.vcpu : b.cpu, ram = b.ram_mib, disk = b.disk_gib;
            if (maintenance)
                throw Error('Maintenance mode');
            if (!/^[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}$/.test(b.name || '') || ![cpu, ram, disk].every(v => Number.isInteger(v) && v > 0) || (kind === 'vm' && !catalog.some(o => o.id === b.os_id && o.available)))
                throw Error('Invalid configuration.');
            if (kind === 'container' && !t.images.some(i => i.name + ':' + i.tag === b.image))
                throw Error('Select a local image.');
            if (b.network !== 'private-default')
                throw Error('Network not approved.');
            if (owned.some(r => r.name === b.name))
                throw Error('Name already used.');
            if (t.resources.length >= u.quota.resources || ['cpu', 'ram_mib', 'disk_gib'].some((k, i) => t.resources.reduce((s, r) => s + Number(r[k as 'cpu' | 'ram_mib' | 'disk_gib']), 0) + [cpu, ram, disk][i] > u.quota[k as 'cpu' | 'ram_mib' | 'disk_gib']))
                throw Error('Quota exceeded.');
            if (u.balance < estimate(kind, cpu, ram, disk))
                throw Error('Insufficient CT.');
            const r = resource(kind, b.name, cpu, ram, disk);
            r.os_id = b.os_id || '';
            r.image = b.image || '';
            t.resources.push(r);
            return job('Create ' + r.name);
        }
        const r = owned.find(x => x.resource_id === rid);
        if (!r)
            throw Error('Resource not found.');
        if (!operation && get)
            return r;
        if (operation === 'logs' && get)
            return [{ time: now(), message: '[Demo] No real workload logs connected.' }];
        if (operation === 'console' && !get)
            throw Error('Real SSH/VNC gateway is not connected in the minimal demo.');
        if (operation === 'actions' && !get) {
            const allowed: Record<string, string[]> = { start: ['stopped'], shutdown: ['running', 'paused'], stop: ['running', 'paused'], force_stop: ['running', 'paused'], pause: ['running'], resume: ['paused'], restart: ['running'], delete: ['stopped'] };
            if (!allowed[action]?.includes(r.state))
                throw Error('Action unavailable in this state.');
            if (['start', 'resume', 'restart'].includes(action) && u.balance < estimate(kind, r.cpu, r.ram_mib, r.disk_gib))
                throw Error('Insufficient CT.');
            if (action === 'delete') {
                if (b.confirm !== r.name)
                    throw Error('Confirmation required.');
                t.resources = t.resources.filter(x => x !== r);
            }
            else {
                r.state = ['start', 'resume', 'restart'].includes(action) ? 'running' : action === 'pause' ? 'paused' : 'stopped';
                r.rate = r.state === 'stopped' ? r.disk_gib * pricing[kind].disk : estimate(kind, r.cpu, r.ram_mib, r.disk_gib);
                r.private_ip = r.state === 'running' ? '10.40.0.' + (20 + t.resources.indexOf(r)) : '';
            }
            return job(action + ' ' + r.name);
        }
    }
    if (path === '/images' && get)
        return t.images;
    if (section === 'images' && rid && method === 'DELETE') {
        if (!t.images.some(i => i.image_id === rid))
            throw Error('Image not found.');
        const i = t.images.find(i => i.image_id === rid)!;
        if (t.resources.some(r => r.image === i.name + ':' + i.tag))
            throw Error('Image in use.');
        t.images = t.images.filter(i => i.image_id !== rid);
        return job('Delete image');
    }
    if (path === '/registry/search')
        return ['nginx', 'alpine', 'postgres', 'redis', 'ubuntu'].filter(n => n.includes(url.searchParams.get('q') || '')).map(name => ({ name, tags: ['latest'], description: 'Demo registry result' }));
    if (path === '/images/pull' && !get) {
        if (!['nginx', 'alpine', 'postgres', 'redis', 'ubuntu'].includes(b.name) || b.tag !== 'latest')
            throw Error('Image unavailable in demo.');
        if (!t.images.some(i => i.name === b.name && i.tag === b.tag))
            t.images.push(image(b.name, b.tag));
        return job('Pull ' + b.name);
    }
    if (path === '/dockerfiles' && get)
        return t.files;
    if (path === '/dockerfiles' && !get) {
        if (!/^(?:[\w-]+\/)*(Dockerfile|Containerfile)$/.test(b.path) || typeof b.content !== 'string' || b.content.length > 65536)
            throw Error('Invalid relative file or content.');
        const existing = t.files.find(f => f.path === b.path);
        if (existing) {
            existing.content = b.content;
            return existing;
        }
        const f = { file_id: id(), path: b.path, content: b.content };
        t.files.push(f);
        return f;
    }
    if (section === 'dockerfiles' && method === 'DELETE') {
        if (!t.files.some(f => f.file_id === rid))
            throw Error('File not found.');
        t.files = t.files.filter(f => f.file_id !== rid);
        return {};
    }
    if (section === 'admin') {
        if (u.role !== 'admin')
            throw Error('Access denied.');
        if (path === '/admin/users' && get)
            return users;
        if (path === '/admin/overview')
            return { users: users.length, active: users.filter(x => x.status === 'active').length, running: [...stores.values()].flatMap(t => t.resources).filter(r => r.state === 'running').length, issued: users.length * 1000 + [...stores.values()].flatMap(t => t.transactions).reduce((s, x) => s + Math.max(0, x.amount), 0) };
        if (path === '/admin/resources')
            return [...stores.values()].flatMap(t => t.resources);
        if (path === '/admin/jobs')
            return [...stores.values()].flatMap(t => t.jobs);
        if (path === '/admin/audit')
            return audit;
        if (path === '/admin/maintenance') {
            if (!get) {
                maintenance = Boolean(b.enabled);
                audit.unshift({ actor: u.username, action: 'Maintenance ' + maintenance, occurred_at: now() });
            }
            return { enabled: maintenance };
        }
        if (path === '/admin/users' && method === 'POST') {
            if (!/^[\w-]+$/.test(b.username) || !/^\S+@\S+\.\S+$/.test(b.email) || !b.reason?.trim() || users.some(x => x.username === b.username || x.email === b.email))
                throw Error('Invalid or duplicate account.');
            const n = makeUser(b.username);
            n.email = b.email;
            n.status = 'inactive';
            users.push(n);
            stores.set(n.user_id, makeData());
            return n;
        }
        if (rid === 'users' && action === 'actions' && !get) {
            const target = users.find(x => x.user_id === operation);
            if (!target || target.role === 'admin' || target.status === 'deleted' || !b.reason?.trim())
                throw Error('Action denied or missing reason.');
            const data = stores.get(target.user_id)!;
            if (targetAction === 'credits') {
                if (!Number.isFinite(b.amount) || !b.amount || target.balance + b.amount < 0)
                    throw Error('Invalid credit amount.');
                target.balance += b.amount;
                data.transactions.push({ type: 'adjustment', amount: b.amount, description: b.reason });
            }
            else if (targetAction === 'activate')
                target.status = 'active';
            else if (['deactivate', 'delete'].includes(targetAction)) {
                if (targetAction === 'delete' && b.confirm !== target.username)
                    throw Error('Confirmation required.');
                target.status = targetAction === 'delete' ? 'deleted' : 'inactive';
                data.resources.forEach(r => { r.state = 'stopped'; r.rate = r.disk_gib * pricing[r.kind].disk; });
                data.sessions.forEach(s => s.state = 'revoked');
            }
            else
                throw Error('Unsupported demo action.');
            audit.unshift({ actor: u.username, action: targetAction + ' ' + target.username, reason: b.reason, occurred_at: now() });
            return job(targetAction + ' ' + target.username);
        }
    }
    throw Error('Operation not available in this demo.');
}
// Run with npm test (Node 22). These tests do not prove real server security.
export function testDemo() {
    const check = (value: boolean, name: string) => { if (!value)
        throw Error('FAIL: ' + name); console.log('PASS: ' + name); };
    const denied = (f: () => any) => { try {
        f();
        return false;
    }
    catch {
        return true;
    } };
    check(catalog.length === 13, '13 operating systems');
    check(estimate('vm', 4, 8192, 80) === 20, '20 CT/hour pricing');
    check(denied(() => demo('/auth/login', 'POST', { username: 'alice', password: 'wrong' })), 'Invalid login');
    demo('/auth/login', 'POST', { username: 'alice', password: 'DemoCloud!2026' });
    const vm = demo('/vms')[0];
    check(denied(() => demo('/admin/users')), 'User cannot access admin');
    demo('/auth/logout', 'POST');
    check(denied(() => demo('/vms')), 'Logout');
    demo('/auth/login', 'POST', { username: 'bob', password: 'DemoCloud!2026' });
    check(demo('/vms').length === 0, 'Separate user data');
    check(denied(() => demo('/vms/' + vm.resource_id)), 'Foreign resource denied');
    check(denied(() => demo('/vms', 'POST', { name: 'too-expensive', vcpu: 4, ram_mib: 8192, disk_gib: 80, os_id: 'ubuntu', network: 'private-default' })), 'Low balance');
    const a = demo('/auth/login', 'POST', { username: 'admin', password: 'DemoCloud!2026' });
    check(a.mfa_required && denied(() => demo('/admin/users')), 'MFA required');
    demo('/auth/mfa', 'POST', { challenge_id: a.challenge_id, code: '123456' });
    check(demo('/admin/users').length === 3, 'Admin access');
    demo('/auth/logout', 'POST');
    demo('/auth/login', 'POST', { username: 'alice', password: 'DemoCloud!2026' });
    const j = demo('/vms', 'POST', { name: 'test-vm', vcpu: 1, ram_mib: 1024, disk_gib: 10, os_id: 'ubuntu', network: 'private-default' });
    const r = demo('/vms').find((x: any) => x.name === 'test-vm');
    check(!!j.job_id && r.state === 'stopped', 'Create VM job');
    demo('/vms/' + r.resource_id + '/actions/start', 'POST');
    check(demo('/vms/' + r.resource_id).state === 'running', 'Start VM');
    demo('/vms/' + r.resource_id + '/actions/shutdown', 'POST');
    demo('/vms/' + r.resource_id + '/actions/delete', 'POST', { confirm: r.name });
    check(!demo('/vms').some((x: any) => x.name === r.name), 'Delete VM');
}
