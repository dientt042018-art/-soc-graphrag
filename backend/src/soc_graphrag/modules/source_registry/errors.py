class SourcePersistenceError(RuntimeError):
    """A Source Registry operation failed."""


class NotFound(SourcePersistenceError):
    pass


class Conflict(SourcePersistenceError):
    pass


class IntegrityViolation(SourcePersistenceError):
    pass


class StorageError(SourcePersistenceError):
    pass


class SourceRegistryServiceError(RuntimeError):
    """A Source Registry service operation failed."""


class AuthenticationRejected(SourceRegistryServiceError):
    pass


class AuthorizationRejected(SourceRegistryServiceError):
    pass


class StorageUnavailable(SourceRegistryServiceError):
    pass


class InvalidServiceInput(SourceRegistryServiceError):
    pass
