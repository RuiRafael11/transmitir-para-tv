import sys, asyncio, argparse
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import server
from aiohttp.test_utils import TestClient,TestServer
async def check():
    args=argparse.Namespace(host='127.0.0.1',viewer='192.0.2.1')
    async with TestClient(TestServer(server.make_app(args))) as c:
        for path in ['/','/audio','/ws']:
            assert (await c.get(path)).status==403
        assert (await c.post('/quit',headers={'Origin':'http://example.invalid'})).status==403
        args.viewer='127.0.0.1'
        assert (await c.get('/')).status==200
        args.host='192.0.2.1'
        assert (await c.post('/quit')).status==403
    print('6 checks OK')
asyncio.run(check())
