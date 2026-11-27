def pytest_configure(config):
    # Registered here, not in pyproject.toml: a change there would make Docker rebuild the image and re-download CLIP
    config.addinivalue_line("markers", "system: needs the real CLIP model (not run by make test)")
