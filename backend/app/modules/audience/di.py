from dishka import Provider, Scope, provide

from app.modules.audience.repository import AudienceRepository


class AudienceProvider(Provider):
    scope = Scope.REQUEST

    audience_repository = provide(AudienceRepository)


def get_audience_providers() -> list[Provider]:
    return [AudienceProvider()]
