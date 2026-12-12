## Tests

- Tests check observable behaviour: inputs → outputs, side effects, and errors raised by the public API.
- Never write tests that check old code, names or modules are gone after a refactor or implementation change (`assert not hasattr(...)`, `pytest.raises(ImportError)` for a removed module, `inspect.getsource`, reading `.py` files). If behaviour didn't change, the existing tests already prove the refactor is safe.
