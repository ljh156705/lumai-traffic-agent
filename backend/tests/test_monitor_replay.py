from datetime import datetime, timedelta
import json
import pytest
from app.tools.alerts import detect
from app.tools.sumo_sim import _capture_frames
from app.api.routes import replay_data
from fastapi import HTTPException
from app import config

def frame(minutes, status):
    t = datetime(2026,12,17,18,0) + timedelta(minutes=minutes)
    return {"ts":str(t),"roads":{"西二环":{"index":status}} if status else {}}

def test_sudden_does_not_leak_future():
    now = frame(0,3)
    alerts = detect(now,[frame(-5,1),now,frame(5,4)],[])
    assert alerts[0]["reasons"] == ["突发加重"]
    assert alerts[0]["normal"] is None
    assert not detect(frame(0,None),[frame(-5,3)],[])

@pytest.mark.parametrize("prior",[[frame(-14,3),frame(-5,3)],[frame(-10,4),frame(-5,None)]])
def test_gap(prior):
    assert detect(frame(0,3),prior,[])[0]["reasons"] == ["单次拥堵"]

def test_baseline():
    history = [{"ts":f"2026-12-{day:02d} 18:00:00","name":"西二环","congestion_index":1}
               for day in (14,15,16,17,18,13)]
    a = detect(frame(0,3), [frame(-10,3),frame(-5,3)],history)[0]
    assert a["days"] == 3 and a["normal"] == 1
    assert a["reasons"] == ["高于同期","连续拥堵"]

def test_capture(tmp_path):
    xml=tmp_path/"trace.xml"
    xml.write_text('<fcd-export><timestep time="30"><vehicle id="fE.1" x="-290" speed="0"/><vehicle id="fE.2" x="-220" speed="10"/><vehicle id="fB.9" x="-280" speed="20"/></timestep></fcd-export>')
    assert _capture_frames(xml,200)==[{"t":30,"cells":[[2,18,1],None]}]

def test_replay_lookup(tmp_path,monkeypatch):
    monkeypatch.setattr(config,"DATA_DIR",tmp_path)
    for key in ["missing","a"*32]:
        with pytest.raises(HTTPException):replay_data(key)
    folder=tmp_path/"replays"
    folder.mkdir()
    file=folder/("a"*32+".json")
    file.write_text("{}")
    assert replay_data("a"*32).path == file
