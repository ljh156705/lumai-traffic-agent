import asyncio, json
import pytest
from app import config
from app.api import routes
from app.tools import amap_traffic as api, amap_regions as regions

def test_queries(monkeypatch):
    keys={"key":"mock-A","key_2":"mock-B","key_3":"mock-C","sig_private_key_2":"second-secret"}
    monkeypatch.setattr(config,"_cache",{"amap":keys})
    monkeypatch.setattr(api,"_rotation",None)
    monkeypatch.setattr(api,"_cursor",None)
    monkeypatch.setattr(regions,"_cache",{})
    monkeypatch.setattr(regions,"_blocked",{})
    calls=[]
    class Client:
        def __init__(self,**kw):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*a):pass
    class Response:
        def raise_for_status(self):pass
        def json(self):return {"status":"1","trafficinfo":{"roads":[{"name":"测试","status":1,"polyline":"116,39;116.1,39"}]}}
    async def send(client,url,params):
        calls.append(params["key"])
        assert ("sig" in params)==(params["key"]=="mock-B")
        return Response()
    monkeypatch.setattr(api.httpx,"AsyncClient",Client)
    monkeypatch.setattr(api,"counted_request",send)
    async def run():
        for k in "ABCA":
            regions._cache.clear()
            assert (await regions.sample())[0]["zones"]==5
            before=len(calls)
            await regions.sample()
            assert len(calls)==before
            assert calls[-5:]==["mock-"+k]*5
        assert len(calls)==20
        await api._get("/weather/weatherInfo",{})
        assert calls[-1]=="mock-A"
        await regions.circle(116,39)
        assert calls[-1]=="mock-B"
    asyncio.run(run())

def test_masked_pool(tmp_path,monkeypatch):
    monkeypatch.setattr(config,"_cache",None)
    monkeypatch.setattr(config,"DATA_DIR",tmp_path)
    monkeypatch.setattr(config,"CONFIG_PATH",tmp_path/"config.json")
    def save(v):
        return asyncio.run(routes.put_config(routes.ConfigUpdate(update={"amap":v})))["config"]["amap"]
    masked=save({"key":"fake-one","key_2":"fake-two","sig_private_key_2":"fake-secret"})
    assert "fake-" not in json.dumps(masked)+config.CONFIG_PATH.read_text("utf8")
    save(masked)
    monkeypatch.setattr(config,"_cache",None)
    assert api.traffic_keys()==(("fake-one",""),("fake-two","fake-secret"))
    with pytest.raises(routes.HTTPException):
        save({"key_3":"fake-two"})
    save({"key_2":"","sig_private_key_2":""})
    assert api.traffic_keys()==(("fake-one",""),)
