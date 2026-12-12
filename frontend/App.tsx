import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { DEMO, request, setSession, clearSession } from './api';
import './style.css';
type Account = {
    user: {
        user_id: string;
        username: string;
        role: string;
    };
    csrf_token: string;
};
const money = (n: any) => typeof n === 'number' ? n.toFixed(2) + ' CT' : '—';
const errorText = (e: unknown) => e instanceof Error ? e.message : 'Request failed.';
const enc = encodeURIComponent;
const label = (s: string) => s.replaceAll('_', ' ').replace(/\b\w/g, c => c.toUpperCase());
const text = (v: any) => v == null || v === '' ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v);
const userPages: Record<string, string> = { 'Overview': '/overview', 'Virtual Machines': '/vms', 'Create VM': '', 'OS Catalog': '/os-catalog', 'Containers': '/containers', 'Create Container': '', 'Dockerfiles': '/dockerfiles', 'Images': '/images', 'DockerHub': '/registry/search', 'Networking': '/networks', 'Monitoring': '/metrics', 'Remote Sessions': '/sessions', 'Wallet': '/wallet', 'Usage': '/usage', 'Pricing': '/pricing', 'Activity': '/activity', 'Jobs': '/jobs', 'Settings': '' };
const adminPages: Record<string, string> = { 'Overview': '/admin/overview', 'Users': '/admin/users', 'Infrastructure': '/admin/resources', 'Quotas': '/admin/users', 'Pricing': '/pricing', 'Wallets/Billing': '/admin/users', 'Security Logs': '/admin/audit', 'Jobs': '/admin/jobs', 'Maintenance': '/admin/maintenance' };
// Sign in and handle the admin verification code.
function Login({ onLogin }: {
    onLogin: (a: Account) => void;
}) {
    const [username, setUsername] = useState(''), [password, setPassword] = useState(''), [challenge, setChallenge] = useState(''), [code, setCode] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false);
    async function submit(e: React.FormEvent) {
        e.preventDefault();
        if (busy)
            return;
        setBusy(true);
        setError('');
        try {
            const result = challenge ? await request('/auth/mfa', 'POST', { challenge_id: challenge, code }) : await request('/auth/login', 'POST', { username, password });
            setPassword('');
            setCode('');
            if (result.mfa_required)
                setChallenge(result.challenge_id);
            else if (result.account)
                onLogin(result.account);
            else
                throw Error('Invalid login response.');
        }
        catch (e) {
            setError(errorText(e));
        }
        finally {
            setBusy(false);
        }
    }
    return <div className="login"><form className="panel" onSubmit={submit}><h1>chmod777</h1><p>Private Cloud Management</p>{DEMO && <p className="notice">Demo mode · No real cloud resources</p>}{error && <p role="alert" className="error">{error}</p>}{challenge ? <label>Verification code<input required autoComplete="one-time-code" value={code} onChange={e => setCode(e.target.value)}/></label> : <><label>Username<input required autoComplete="username" value={username} onChange={e => setUsername(e.target.value)}/></label><label>Password<input required type="password" autoComplete="current-password" value={password} onChange={e => setPassword(e.target.value)}/></label></>}<button disabled={busy}>{busy ? 'Please wait…' : challenge ? 'Verify' : 'Sign in'}</button></form></div>;
}
// Reusable table: filtering, pagination and row actions.
function Table({ rows, fields, actions }: {
    rows: any[];
    fields: string[];
    actions?: (r: any) => React.ReactNode;
}) {
    const [query, setQuery] = useState(''), [page, setPage] = useState(0);
    const filtered = rows.filter(r => fields.some(f => text(r[f]).toLowerCase().includes(query.toLowerCase()))), max = Math.max(0, Math.ceil(filtered.length / 10) - 1), index = Math.min(page, max);
    return <div className="panel"><input className="search" aria-label="Search table" placeholder="Search..." value={query} onChange={e => { setQuery(e.target.value); setPage(0); }}/><div className="table-wrap"><table><thead><tr>{fields.map(f => <th key={f}>{label(f)}</th>)}{actions && <th>Actions</th>}</tr></thead><tbody>{filtered.slice(index * 10, index * 10 + 10).map((r, i) => <tr key={r.resource_id || r.user_id || r.job_id || r.image_id || r.event_id || r.session_id || r.file_id || i}>{fields.map(f => <td key={f}>{f === 'state' || f === 'status' ? <span className={'status ' + r[f]}>{text(r[f])}</span> : f === 'rate' || f === 'cost' || f === 'balance' ? money(r[f]) : f === 'ram_mib' && typeof r[f] === 'number' ? r[f] / 1024 + ' GiB' : text(r[f])}</td>)}{actions && <td><div className="actions">{actions(r)}</div></td>}</tr>)}</tbody></table>{!filtered.length && <p className="muted">No records found.</p>}</div><div className="actions"><button className="secondary" disabled={index === 0} onClick={() => setPage(index - 1)}>Previous</button><span>{index + 1} / {max + 1} · {filtered.length} records</span><button className="secondary" disabled={index >= max} onClick={() => setPage(index + 1)}>Next</button></div></div>;
}
// Dashboard summary cards.
function Stats({ items }: {
    items: [
        string,
        any
    ][];
}) { return <div className="stats">{items.map(([k, v]) => <div className="panel" key={k}><span>{k}</span><h2>{text(v)}</h2></div>)}</div>; }
// One simple form for VM or container creation.
function CreateResource({ kind, go }: {
    kind: 'vm' | 'container';
    go: (page: string) => void;
}) {
    const [options, setOptions] = useState<any[]>([]), [networks, setNetworks] = useState<any[]>([]), [name, setName] = useState(''), [choice, setChoice] = useState(''), [cpu, setCpu] = useState(2), [ram, setRam] = useState(2), [disk, setDisk] = useState(20), [network, setNetwork] = useState(''), [guest, setGuest] = useState('ubuntu'), [sshKey, setSshKey] = useState(''), [connection, setConnection] = useState('both'), [estimate, setEstimate] = useState<any>(null), [error, setError] = useState(''), [busy, setBusy] = useState(false);
    useEffect(() => { let active = true; Promise.all([request(kind === 'vm' ? '/os-catalog' : '/images'), request('/networks')]).then(([a, n]) => { if (!active)
        return; setOptions(a); setNetworks(n); setChoice(kind === 'vm' ? (a.find((x: any) => x.available && x.id === 'ubuntu') || a.find((x: any) => x.available))?.id || '' : a[0] ? a[0].name + ':' + a[0].tag : ''); setNetwork(n[0]?.network_id || ''); }).catch(e => active && setError(errorText(e))); return () => { active = false; }; }, [kind]);
    async function quote() { setError(''); setEstimate(null); try {
        setEstimate(await request('/pricing/estimate', 'POST', { kind, cpu, ram_mib: ram * 1024, disk_gib: disk }));
    }
    catch (e) {
        setError(errorText(e));
    } }
    async function submit(e: React.FormEvent) {
        e.preventDefault();
        if (busy)
            return;
        setBusy(true);
        setError('');
        try {
            const common = { name, ram_mib: ram * 1024, disk_gib: disk, network };
            await request(kind === 'vm' ? '/vms' : '/containers', 'POST', kind === 'vm' ? { ...common, vcpu: cpu, os_id: choice, hostname: name, guest_username: guest, connection, ...(sshKey.trim() ? { ssh_public_key: sshKey.trim() } : {}) } : { ...common, cpu, image: choice, source: 'existing', ports: [], command: [], environment: [], restart_policy: 'no' });
            go('Jobs');
        }
        catch (e) {
            setError(errorText(e));
        }
        finally {
            setBusy(false);
        }
    }
    return <form className="panel form" onSubmit={submit}><h2>Resource configuration</h2>{error && <p className="error" role="alert">{error}</p>}<label>Name<input required pattern="[A-Za-z0-9][A-Za-z0-9_\-]{0,62}" value={name} onChange={e => setName(e.target.value)}/></label><label>{kind === 'vm' ? 'Operating system' : 'Local image'}<select required value={choice} onChange={e => setChoice(e.target.value)}>{options.map(o => <option key={o.id || o.image_id} disabled={kind === 'vm' && !o.available} value={kind === 'vm' ? o.id : o.name + ':' + o.tag}>{kind === 'vm' ? o.name + (o.available ? '' : ' (Unavailable)') : o.name + ':' + o.tag}</option>)}</select></label><div className="stats">{[['CPU', cpu, setCpu], ['RAM (GiB)', ram, setRam], ['Disk (GiB)', disk, setDisk]].map(([title, v, set]: any) => <label key={title}>{title}<input required type="number" min="1" step="1" value={v} onChange={e => { set(Number(e.target.value)); setEstimate(null); }}/></label>)}</div><label>Network<select required value={network} onChange={e => setNetwork(e.target.value)}>{networks.map(n => <option key={n.network_id} value={n.network_id}>{n.name}</option>)}</select></label>{kind === 'vm' && <><label>Guest username<input required value={guest} onChange={e => setGuest(e.target.value)}/></label><label>SSH public key (optional)<textarea value={sshKey} onChange={e => setSshKey(e.target.value)}/></label><label>Connection<select value={connection} onChange={e => setConnection(e.target.value)}><option value="both">SSH & VNC</option><option value="ssh">SSH</option><option value="vnc">VNC</option></select></label></>}<div className="actions"><button type="button" className="secondary" onClick={quote}>Estimate cost</button>{estimate && <span>{money(estimate.hourly)} / hour · {money(estimate.daily)} / day</span>}</div><p className="muted">Charges depend on allocated resources and runtime. The server validates quotas and pricing.</p><button disabled={busy || !choice || !network}>Create {kind === 'vm' ? 'VM' : 'container'}</button></form>;
}
// Load the selected page and send actions to the API.
function Page({ page, path, admin, go }: {
    page: string;
    path: string;
    admin: boolean;
    go: (p: string) => void;
}) {
    const [data, setData] = useState<any>(null), [error, setError] = useState(''), [notice, setNotice] = useState(''), [busy, setBusy] = useState(false), [refresh, setRefresh] = useState(0), [search, setSearch] = useState(''), [filePath, setFilePath] = useState('Dockerfile'), [content, setContent] = useState('FROM nginx:alpine\n'), [details, setDetails] = useState('');
    useEffect(() => { if (!path)
        return; let active = true; setError(''); request(path + (page === 'DockerHub' ? '?q=' + enc(search) : '')).then(d => { if (active)
        setData(d); }).catch(e => { if (active) {
        setData(null);
        setError(errorText(e));
    } }); return () => { active = false; }; }, [path, refresh, search, page]);
    async function run(url: string, method = 'POST', body: any = {}) { if (busy)
        return; setBusy(true); setError(''); setNotice(''); try {
        const r = await request(url, method, body);
        setNotice(r?.job_id ? 'Job accepted. Check Jobs for its result.' : 'Request completed.');
        setRefresh(x => x + 1);
    }
    catch (e) {
        setError(errorText(e));
    }
    finally {
        setBusy(false);
    } }
    function resourceActions(r: any) { const base = (r.kind === 'container' || page === 'Containers' ? '/containers' : '/vms') + '/' + enc(r.resource_id); const buttons = r.state === 'running' ? ['restart', 'pause', 'shutdown', 'force_stop'] : r.state === 'paused' ? ['resume', 'shutdown'] : r.state === 'stopped' ? ['start', 'delete'] : []; return <>{buttons.map(a => <button key={a} disabled={busy} className={a === 'delete' ? 'danger' : 'secondary'} onClick={() => { if (window.confirm(label(a) + ' ' + r.name + '?'))
        run(base + '/actions/' + a, 'POST', a === 'delete' ? { confirm: r.name, retain_disk: false } : {}); }}>{label(a)}</button>)}<button className="secondary" onClick={async () => { try {
        const d = await request(base);
        setDetails(`${d.name} · ID: ${d.resource_id} · ${d.state} · ${d.private_ip || 'No IP'} · ${money(d.cost)} consumed`);
    }
    catch (e) {
        setError(errorText(e));
    } }}>Details</button>{r.kind === 'container' && <button className="secondary" onClick={async () => { try {
        const logs = await request(base + '/logs');
        setDetails(logs.map((l: any) => l.message).join('\n'));
    }
    catch (e) {
        setError(errorText(e));
    } }}>Logs</button>}</>; }
    function userActions(u: any) { return u.role === 'admin' || u.status === 'deleted' ? null : <>{[u.status === 'active' ? 'deactivate' : 'activate', 'credits', 'delete'].map(a => <button className={a === 'delete' ? 'danger' : 'secondary'} disabled={busy} key={a} onClick={() => { const reason = window.prompt('Audit reason for ' + a); if (!reason?.trim())
        return; const body: any = { reason }; if (a === 'credits') {
        const value = window.prompt('Credit adjustment (CT)');
        if (value === null || !value.trim())
            return;
        body.amount = Number(value);
        if (!Number.isFinite(body.amount))
            return;
    } if (a === 'delete') {
        body.confirm = window.prompt('Type username to confirm deletion: ' + u.username);
        if (body.confirm !== u.username)
            return;
    } run('/admin/users/' + enc(u.user_id) + '/actions/' + a, 'POST', body); }}>{label(a)}</button>)}</>; }
    if (page === 'Create VM' || page === 'Create Container')
        return <CreateResource kind={page === 'Create VM' ? 'vm' : 'container'} go={go}/>;
    if (page === 'Settings')
        return <div className="panel"><h2>Account settings</h2><p>Use the profile menu to sign out. Profile editing and password changes require backend integration.</p></div>;
    let view: React.ReactNode = null;
    if (data !== null) {
        if (page === 'Overview')
            view = admin ? <Stats items={[['Users', data.users], ['Active users', data.active], ['Running resources', data.running], ['Issued credits', money(data.issued)]]}/> : <><Stats items={[['Wallet', money(data.wallet?.balance)], ['Virtual machines', data.vms?.length], ['Containers', data.containers?.length], ['Estimated hourly', money(data.estimated_hourly)]]}/><h2>Recent activity</h2><Table rows={data.activity || []} fields={['action', 'result', 'occurred_at']}/></>;
        else if (['Virtual Machines', 'Containers', 'Infrastructure'].includes(page))
            view = <>{!admin && <button onClick={() => go(page === 'Containers' ? 'Create Container' : 'Create VM')}>+ Create {page === 'Containers' ? 'container' : 'VM'}</button>}<Table rows={data} fields={['name', page === 'Containers' ? 'image' : page === 'Infrastructure' ? 'kind' : 'os_id', 'state', 'cpu', 'ram_mib', 'disk_gib', 'rate']} actions={admin ? undefined : resourceActions}/></>;
        else if (page === 'OS Catalog')
            view = <Table rows={data} fields={['name', 'available', 'support', 'ssh', 'vnc']}/>;
        else if (page === 'Wallet')
            view = <><Stats items={[['Balance', money(data.balance)], ['Received', money(data.received)], ['Spent', money(data.spent)]]}/>{data.balance < 50 && <p className="notice">Low credit balance. Contact an administrator.</p>}<Table rows={data.transactions || []} fields={['type', 'amount', 'description', 'state']}/></>;
        else if (page === 'Pricing')
            view = <><p>Virtual credits only. Rates are provided by the API.</p><Table rows={['vm', 'container'].map(k => ({ kind: k, cpu: data[k]?.cpu, ram: data[k]?.ram, disk: data[k]?.disk }))} fields={['kind', 'cpu', 'ram', 'disk']}/><p className="muted">CT per allocated CPU / GiB RAM / GiB storage per hour. Stopped storage can still incur charges.</p></>;
        else if (page === 'Dockerfiles')
            view = <><form className="panel form" onSubmit={e => { e.preventDefault(); run('/dockerfiles', 'POST', { path: filePath, content }); }}><label>Relative file path<input required value={filePath} onChange={e => setFilePath(e.target.value)}/></label><label>Dockerfile content<textarea rows={6} value={content} onChange={e => setContent(e.target.value)}/></label><button disabled={busy}>Save file</button></form><Table rows={data} fields={['path']} actions={f => <><button className="secondary" onClick={() => { setFilePath(f.path); setContent(f.content); }}>Edit</button><button className="danger" disabled={busy} onClick={() => window.confirm('Delete this file?') && run('/dockerfiles/' + enc(f.file_id), 'DELETE')}>Delete</button></>}/></>;
        else if (page === 'DockerHub')
            view = <Table rows={data} fields={['name', 'description', 'tags']} actions={r => <button disabled={busy || !r.tags?.length} onClick={() => run('/images/pull', 'POST', { name: r.name, tag: r.tags[0] })}>Pull {r.tags?.[0]}</button>}/>;
        else if (page === 'Images')
            view = <Table rows={data} fields={['name', 'tag', 'scan', 'created_at']} actions={r => <button className="danger" disabled={busy} onClick={() => window.confirm('Delete image?') && run('/images/' + enc(r.image_id), 'DELETE')}>Delete</button>}/>;
        else if (page === 'Users')
            view = <><button disabled={busy} onClick={() => { const username = window.prompt('Username'); if (!username)
                return; const email = window.prompt('Email'); if (!email)
                return; const reason = window.prompt('Invitation reason'); if (reason?.trim())
                run('/admin/users', 'POST', { username, email, reason }); }}>+ Invite user</button><Table rows={data} fields={['username', 'email', 'role', 'status', 'balance']} actions={userActions}/></>;
        else if (page === 'Quotas')
            view = <Table rows={data.map((u: any) => ({ username: u.username, ...u.quota }))} fields={['username', 'cpu', 'ram_mib', 'disk_gib', 'resources']}/>;
        else if (page === 'Wallets/Billing')
            view = <Table rows={data} fields={['username', 'balance', 'status']} actions={userActions}/>;
        else if (page === 'Maintenance')
            view = <div className="panel"><h2>Maintenance: {data.enabled ? 'Enabled' : 'Disabled'}</h2><button disabled={busy} onClick={() => { const reason = window.prompt('Maintenance reason'); if (reason?.trim())
                run(path, 'POST', { enabled: !data.enabled, reason, message: reason }); }}>{data.enabled ? 'Disable' : 'Enable'}</button></div>;
        else if (page === 'Monitoring')
            view = data.length ? <Table rows={data} fields={['time', 'cpu', 'ram', 'storage', 'network']}/> : <div className="panel">No live metrics available. Connect the monitoring API.</div>;
        else if (page === 'Remote Sessions')
            view = <><p className="notice">Live SSH/VNC is not included in this minimal frontend. Connect the authorized gateway before enabling consoles.</p><Table rows={data} fields={['resource_name', 'kind', 'state', 'connected_at', 'duration_seconds']} actions={s => s.state === 'active' && <button className="danger" disabled={busy} onClick={() => window.confirm('End session?') && run('/sessions/' + enc(s.session_id) + '/terminate')}>Terminate</button>}/></>;
        else {
            const fields: Record<string, string[]> = { 'Networking': ['name', 'cidr', 'status'], 'Usage': ['resource_name', 'event_type', 'billable_seconds', 'cost', 'occurred_at'], 'Activity': ['action', 'result', 'occurred_at'], 'Jobs': ['name', 'state', 'progress', 'created_at'], 'Security Logs': ['actor', 'action', 'reason', 'occurred_at'] };
            view = <Table rows={Array.isArray(data) ? data : []} fields={fields[page] || []}/>;
        }
    }
    return <><div className="actions toolbar"><button className="secondary" onClick={() => { setRefresh(x => x + 1); }}>Refresh</button>{page === 'DockerHub' && <input placeholder="Search registry" aria-label="Search registry" value={search} onChange={e => setSearch(e.target.value)}/>}</div>{error && <p className="error" role="alert">{error}</p>}{notice && <p className="notice" role="status">{notice}</p>}{details && <div className="panel"><pre>{details}</pre><button className="secondary" onClick={() => setDetails('')}>Close</button></div>}{data === null && !error ? <p>Loading…</p> : view}</>;
}
// Shared sidebar and navigation for user or administrator.
function Portal({ account, onLogout }: {
    account: Account;
    onLogout: () => void;
}) {
    const admin = account.user.role === 'admin', pages = admin ? adminPages : userPages;
    const [page, setPage] = useState('Overview'), [dark, setDark] = useState(false), [menu, setMenu] = useState(false), [loggingOut, setLoggingOut] = useState(false), [error, setError] = useState('');
    async function logout() { if (loggingOut)
        return; setLoggingOut(true); setError(''); try {
        await request('/auth/logout', 'POST');
        onLogout();
    }
    catch (e) {
        setError(errorText(e));
    }
    finally {
        setLoggingOut(false);
    } }
    return <div className={'shell ' + (dark ? 'dark' : '')}><aside className={menu ? 'open' : ''}><h2>chmod777</h2><small>{admin ? 'Admin Portal' : 'User Portal'}</small><nav>{Object.keys(pages).map(p => <button key={p} className={p === page ? 'active' : ''} onClick={() => { setPage(p); setMenu(false); }}>{p}</button>)}</nav></aside><main><header><div className="actions"><button className="secondary mobile" onClick={() => setMenu(!menu)}>Menu</button><strong>{account.user.username} · {admin ? 'Admin' : 'User'}</strong></div><div className="actions"><button className="secondary" onClick={() => setDark(!dark)}>{dark ? 'Light' : 'Dark'}</button><button disabled={loggingOut} onClick={logout}>Logout</button></div></header><article>{DEMO && <div className="notice">Independent demo · simulated API, no real VMs or containers</div>}{error && <p className="error">{error}</p>}<h1>{page}</h1><Page key={page} page={page} path={pages[page]} admin={admin} go={setPage}/></article></main></div>;
}
// Restore the current session and mount the appropriate portal.
function App() {
    const [account, setAccount] = useState<Account | null>(null), [loading, setLoading] = useState(true);
    function login(a: Account) { setSession(a.csrf_token); setAccount(a); }
    function logout() { clearSession(); setAccount(null); }
    useEffect(() => { let active = true; request('/auth/session').then(a => { if (active)
        login(a); }).catch(() => { }).finally(() => { if (active)
        setLoading(false); }); window.addEventListener('session-ended', logout); return () => { active = false; window.removeEventListener('session-ended', logout); }; }, []);
    return loading ? <div className="login">Loading…</div> : account ? <Portal key={account.user.user_id} account={account} onLogout={logout}/> : <Login onLogin={login}/>;
}
createRoot(document.getElementById('root')!).render(<App />);
