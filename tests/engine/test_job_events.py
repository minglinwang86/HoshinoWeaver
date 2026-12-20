import pytest
from hoshicore.engine.job_events import read_events
from hoshicore.engine.ai_protocol import ServiceError


def test_resume_at_partial_record(tmp_path):
    p = tmp_path / 'events.jsonl'
    assert read_events(tmp_path)['events'] == []
    p.write_bytes(b'{"event":"one"}\n{"event":"two"}\n{"event":')
    page = read_events(tmp_path, limit=1)
    assert page['has_more'] and page['events'] == [{"event":"one"}]
    page = read_events(tmp_path, page['next_cursor'])
    assert page['events'] == [{"event":"two"}]
    with p.open('ab') as stream:
        stream.write(b'"three"}\n')
    assert read_events(tmp_path, page['next_cursor'])['events'] == [{"event":"three"}]
    for args in [(1, 10), (True, 5), (0, 101), (0, -1), (1024, 1)]:
        with pytest.raises(ServiceError):
            read_events(tmp_path, *args)
