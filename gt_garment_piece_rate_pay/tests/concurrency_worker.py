"""Real independent ORM approval transaction, launched by test_t46.

Each worker loads its own Odoo registry. This avoids the Odoo server's registry
lock held around post-install tests, while testing real commit/retry behavior.
"""
import argparse
import json
import sys
from pathlib import Path


def main():
    parser=argparse.ArgumentParser()
    for key in ('source','config','database','log','data'):
        parser.add_argument('--'+key,required=True)
    for key in ('user','company','rate'):
        parser.add_argument('--'+key,type=int,required=True)
    args=parser.parse_args()
    if not args.database.startswith('gpr_p1_test_'):
        parser.error('Only disposable GPR databases are allowed')
    sys.path.insert(0,str(Path(args.source)))
    from odoo import api
    from odoo.tools import config
    from odoo.netsvc import init_logger
    from odoo.modules.registry import Registry
    from odoo.exceptions import ValidationError
    from psycopg2.errors import SerializationFailure
    config.parse_config(['-c',args.config,'-d',args.database,'--no-http',
                         '--data-dir',args.data,'--logfile',args.log])
    init_logger()
    registry=Registry(args.database)
    ready=False
    retries=0
    for attempt in range(3):
        try:
            with registry.cursor() as cr:
                cr.execute("SET LOCAL lock_timeout = '15s'")
                cr.execute("SELECT pg_backend_pid(), current_setting('transaction_isolation')")
                backend,isolation=cr.fetchone()
                assert isolation=='repeatable read',isolation
                env=api.Environment(cr,args.user,{'allowed_company_ids':[args.company]})
                rate=env['gt.gpr.rate'].browse(args.rate)
                assert rate.state=='draft'
                if not ready:
                    print('GPR_READY '+json.dumps({'backend':backend,'isolation':isolation}),flush=True)
                    assert sys.stdin.readline().strip()=='GO'
                    ready=True
                rate.action_approve()
                cr.commit()
            outcome='approved'
            break
        except SerializationFailure:
            retries+=1
        except ValidationError:
            outcome='overlap_rejected'
            break
    else:
        raise RuntimeError('Serialization retry limit exceeded')
    print('GPR_RESULT '+json.dumps({'status':outcome,'backend':backend,'retries':retries}),flush=True)


if __name__=='__main__':
    main()
