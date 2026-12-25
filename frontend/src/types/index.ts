export type Role = 'user'|'admin';
export type State = 'creating'|'stopped'|'running'|'paused'|'stopping'|'failed'|'deleting'|'deleted';
export type Kind = 'vm'|'container';
export type ConsoleKind = 'ssh'|'vnc'|'terminal';
export interface User {user_id:string;username:string;email:string;role:Role;status:'active'|'inactive'|'deleted';last_login:string;dashboard_session_seconds?:number;balance:number;quota:Quota;vm_count?:number;container_count?:number}
export interface Quota {cpu:number;ram_mib:number;disk_gib:number;resources:number}
export interface SessionAccount {user:User;csrf_token:string;expires_at:string}
export interface LoginResult {account?:SessionAccount;mfa_required?:boolean;challenge_id?:string}
export interface OS {id:string;name:string;family:string;version:string;logo:string;recommended:string;support:string;available:boolean;ssh:boolean;vnc:boolean;guest_password_mode?:"automatic"|"unsupported"|"manual";min_cpu:number;min_ram_mib:number;min_disk_gib:number}
export interface Resource {resource_id:string;kind:Kind;name:string;os_id?:string;image?:string;state:State;cpu:number;ram_mib:number;disk_gib:number;private_ip?:string;network:string;created_at:string;runtime_seconds:number;cost:number;rate:number;ports?:string[];volume?:string;connection?:'ssh'|'vnc'|'both';updated_at:string;billing_status?:'stopped_for_billing'}
export interface VMConfig {name:string;os_id:string;vcpu:number;ram_mib:number;disk_gib:number;hostname:string;guest_username:string;password?:string;ssh_public_key?:string;network:string;connection:'ssh'|'vnc'|'both'}
export interface ContainerConfig {name:string;source:'existing'|'registry'|'build';image:string;cpu:number;ram_mib:number;disk_gib:number;network:string;ports:string[];command:string[];environment:{name:string;value:string;secret:boolean}[];restart_policy:'no'|'on-failure'|'always';dockerfile_id?:string;volume?:string}
export interface Job {job_id:string;name:string;logs?:string[];state:'pending'|'running'|'succeeded'|'failed'|'cancelled';progress:number;resource_id?:string;created_at:string;message:string}
export interface ImageRecord {image_id:string;name:string;tag:string;digest:string;size_mib:number;created_at:string;scan:'passed'|'pending'|'denied';critical:number;high:number;scan_at?:string}
export interface Dockerfile {file_id:string;path:string;content:string;updated_at:string}
export interface RegistryResult {name:string;description:string;official:boolean;tags:string[]}
export interface RemoteSession {session_id:string;resource_id:string;resource_name:string;kind:ConsoleKind;state:'active'|'ended'|'revoked';connected_at:string;ended_at?:string;last_activity:string;duration_seconds:number}
export interface ConsoleTicket {session_id:string;endpoint:string;ticket?:string;expires_at:string;fixture?:boolean}
export interface Pricing {version:string;vm:{cpu:number;ram:number;disk:number};container:{cpu:number;ram:number;disk:number};paused_compute:boolean;stopped_storage:boolean}
export interface Estimate {version:string;cpu_cost:number;ram_cost:number;disk_cost:number;hourly:number;daily:number;monthly:number;balance:number;affordable_hours:number|null;stopped_hourly:number;paused_hourly:number}
export interface Transaction {transaction_id:string;type:'credit'|'charge';amount:number;state:'pending'|'settled';description:string;created_at:string}
export interface Wallet {balance:number;received:number;spent:number;arrears:number;storage_charge:number;transactions:Transaction[]}
export interface Usage {event_id:string;resource_id:string;resource_name:string;resource_type:string;event_type:string;billable_seconds:number;duration_seconds:number;pricing_version:string;cost:number;occurred_at:string}
export interface Activity {event_id:string;actor:string;action:string;target?:string;reason?:string;result:string;occurred_at:string}
export interface Metric {time:string;cpu:number|null;ram:number|null;storage:number|null;network:number|null;spend:number|null}
export interface Network {network_id:string;name:string;cidr:string;status:string}
export interface Overview {wallet:Wallet;vms:Resource[];containers:Resource[];images:number;templates:number;sessions:number;quota:Quota;allocated:Quota;host_available?:Quota;metrics:Metric[];activity:Activity[];alerts:string[];updated_at:string;estimated_hourly:number}
export interface AdminOverview {users:number;active:number;inactive:number;deleted:number;running:number;issued:number;spent:number;failed_auth:number;capacity:Quota;health:string;metrics:Metric[];activity:Activity[]}
export interface AdminUserDetail {user:User;resources:Resource[];wallet:Wallet;sessions:RemoteSession[];activity:Activity[];usage?:Usage[];jobs?:Job[]}
export interface LogEntry {time:string;message:string}
export interface Envelope<T> {data:T;request_id:string}
