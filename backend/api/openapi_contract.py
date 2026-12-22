"""Document the actual cookie/CSRF/origin and error envelope middleware."""
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute
from backend.schemas.closeout_responses import models_for_route, JobResponse, ResourceResponse

class ContractRoute(APIRoute):
    def __init__(self,path,endpoint,**kwargs):
        name=kwargs.get('name') or endpoint.__name__
        kwargs['response_model']=models_for_route(name,path)
        kwargs['response_model_exclude_unset']=True
        if name=='rename_vm':
            kwargs['responses']={**(kwargs.get('responses') or {}),202:{'model':JobResponse,'description':'Queued configuration; poll job'}}
        super().__init__(path,endpoint,**kwargs)


def attach_contract(app):
    def build():
        if app.openapi_schema is not None:return app.openapi_schema
        schema=get_openapi(title=app.title,version=app.version,routes=app.routes)
        schema['info']['description']='Independent control plane, mock providers only. Production is disabled. 202 means queued, not completed.'
        components=schema.setdefault('components',{})
        components.setdefault('securitySchemes',{}).update({
            'SessionCookie':{'type':'apiKey','in':'cookie','name':'__Host-chmod777_session','description':'Secure HttpOnly SameSite=Strict cookie; use browser credentials: include.'},
            'CsrfHeader':{'type':'apiKey','in':'header','name':'X-CSRF-Token','description':'Send the readable __Host-chmod777_csrf cookie value for authenticated mutations.'}
        })
        components.setdefault('schemas',{})['ErrorEnvelope']={
            'type':'object','required':['error','request_id'],
            'properties':{'error':{'type':'object','required':['code','message'],'properties':{
                'code':{'type':'string','examples':['invalid_input','not_found','csrf_failed']},'message':{'type':'string'}}},
                'request_id':{'type':'string'}}}
        public={'/api/v1/auth/register','/api/v1/auth/login','/api/v1/auth/password-reset','/api/v1/auth/password-reset/confirm'}
        error={'description':'Sanitized failure; inspect error.code and request_id. No cross-tenant existence or request secrets disclosed.',
            'content':{'application/json':{'schema':{'$ref':'#/components/schemas/ErrorEnvelope'}}}}
        for path,operations in schema['paths'].items():
            for method,op in operations.items():
                if method not in {'get','post','patch','delete','put'}:continue
                mutation=method not in {'get','head'}
                op['security']=[] if path in public else [{'SessionCookie':[],**({'CsrfHeader':[]} if mutation else {})}]
                if mutation:
                    op.setdefault('parameters',[]).append({'name':'Origin','in':'header','required':True,
                        'schema':{'type':'string'},'description':'Must exactly match configured HTTPS APP_ORIGIN.'})
                responses=op.setdefault('responses',{})
                responses['default']=error
                if path=='/api/v1/vms/{rid}' and method=='patch':
                    responses['200']['content']['application/json']['schema']={'$ref':'#/components/schemas/ResourceResponse'}
                    op['description']='Name-only update: 200. CPU/RAM/disk (optionally with name): Idempotency-Key required; 202 persistent job.'
                if '422' in responses: responses['422']={**error,'description':'Invalid request fields (invalid_input)'}
        app.openapi_schema=schema
        return schema
    app.openapi=build
