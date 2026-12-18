"""Protected container configuration. Tokens are bound to tenant and resource.
Mock providers never decrypt. A future separately authorized worker adapter may
resolve the envelope just in time, with a dedicated secret key, never in logs.
"""
import base64
import hashlib
import hmac
import json
from cryptography.fernet import Fernet

def checked_key(key):
    if not key:
        raise RuntimeError('CONTAINER_SECRET_KEY is required for development')
    Fernet(key.encode())
    return key

def container_fingerprint(key, owner, operation, name, config):
    # Keyed digest prevents offline guessing of low-entropy environment secrets.
    raw = json.dumps([owner, operation, name, config], sort_keys=True, separators=(',', ':')).encode()
    domain_key = hmac.new(base64.urlsafe_b64decode(key), b'chmod777/container-idempotency/v1', hashlib.sha256).digest()
    return hmac.new(domain_key, raw, hashlib.sha256).hexdigest()

def protect_config(key, owner, resource_id, config):
    protected = dict(config)
    environment = protected.pop('environment', {})
    if environment:
        raw = json.dumps({'owner_id': owner, 'resource_id': resource_id, 'environment': environment},
                         sort_keys=True, separators=(',', ':')).encode()
        protected['environment_encrypted'] = Fernet(key.encode()).encrypt(raw).decode()
    return protected

def resolve_environment(key, context, resource):
    """For a trusted worker only, after job and tenant authorization."""
    if resource.kind != 'container' or context.owner_id != resource.owner_id or context.resource_id != resource.id:
        raise ValueError('secret_scope_mismatch')
    if context.operation not in {'create','start','restart','resume'}:
        raise ValueError('secret_operation_forbidden')
    if 'environment' in resource.config:
        raise ValueError('unprotected_environment')
    ciphertext = resource.config.get('environment_encrypted')
    if not ciphertext:
        return {}
    data = json.loads(Fernet(key.encode()).decrypt(ciphertext.encode()))
    if data['owner_id'] != resource.owner_id or data['resource_id'] != resource.id:
        raise ValueError('secret_scope_mismatch')
    return data['environment']
