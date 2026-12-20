def test_decode_failure_never_contributes_header_exposure(monkeypatch):
    from hoshicore.component import dataloader

    monkeypatch.setattr(dataloader, "load_img", lambda path: None)
    monkeypatch.setattr(dataloader, "read_exif_data", lambda path: {"ExposureTime": "10/1"})
    loader = dataloader.ImgFileListLoader(None, 1, {})
    assert loader._load_frame("truncated.jpg", True) == (None, None)
