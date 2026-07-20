from dataclasses import dataclass, field


@dataclass
class TradeObjects:

    limit=None

    tp=None

    sl=None

    markers:list=field(default_factory=list)


@dataclass
class StructureObjects:

    objects:list=field(default_factory=list)