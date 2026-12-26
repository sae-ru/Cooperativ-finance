"""Pure calculations for verified reserves and deterministic rationing."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
from enum import StrEnum
from fractions import Fraction

from cooperative_clearing.shared.domain.errors import DomainError


class CrisisType(StrEnum):
    PAYMENT_FAILURE = "PAYMENT_FAILURE"
    CONNECTIVITY_LOSS = "CONNECTIVITY_LOSS"
    CRITICAL_SHORTAGE = "CRITICAL_SHORTAGE"
    ENERGY_FAILURE = "ENERGY_FAILURE"
    LOGISTICS_FAILURE = "LOGISTICS_FAILURE"
    KEY_COMPROMISE = "KEY_COMPROMISE"
    MASS_DEFAULT = "MASS_DEFAULT"
    WAREHOUSE_INCIDENT = "WAREHOUSE_INCIDENT"
    PROTOCOL_INCOMPATIBILITY = "PROTOCOL_INCOMPATIBILITY"


class CrisisCapability(StrEnum):
    RESTRICT_NEW_RIGHTS = "RESTRICT_NEW_RIGHTS"
    REQUIRE_STRONGER_EVIDENCE = "REQUIRE_STRONGER_EVIDENCE"
    OPEN_OFFLINE_EPOCH = "OPEN_OFFLINE_EPOCH"
    PRIORITIZE_CRITICAL_RESOURCES = "PRIORITIZE_CRITICAL_RESOURCES"
    ENABLE_RATIONING = "ENABLE_RATIONING"
    FREEZE_DISPUTED_OBJECTS = "FREEZE_DISPUTED_OBJECTS"
    ENABLE_PAPER_FORMS = "ENABLE_PAPER_FORMS"
    RESTRICT_FEDERATION = "RESTRICT_FEDERATION"
    ENHANCED_AUDIT = "ENHANCED_AUDIT"


class ReserveLevel(StrEnum):
    UNKNOWN = "UNKNOWN"
    NORMAL = "NORMAL"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class QualityStatus(StrEnum):
    ACCEPTED = "ACCEPTED"
    DEGRADED = "DEGRADED"
    REJECTED = "REJECTED"


class RationFormula(StrEnum):
    EQUAL_PER_MEMBER = "EQUAL_PER_MEMBER"
    WEIGHTED_PRIORITY = "WEIGHTED_PRIORITY"


@dataclass(frozen=True, slots=True)
class ReserveAssessment:
    verified: Decimal
    committed: Decimal
    available: Decimal
    consumption_per_day: Decimal
    coverage_days: Decimal | None
    level: ReserveLevel


@dataclass(frozen=True, slots=True)
class EligibleMember:
    member_id: str
    weight: int = 1
    need: Decimal | None = None


@dataclass(frozen=True, slots=True)
class RationShare:
    member_id: str
    weight: int
    quantity: Decimal


def crisis_error(code: str, status_code: int = 409) -> DomainError:
    return DomainError(
        code=code,
        message_key=f"errors.crisis.{code.lower()}",
        status_code=status_code,
    )


def quantity(value: Decimal | str, *, allow_zero: bool = False) -> Decimal:
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise crisis_error("QUANTITY_INVALID", 422) from exc
    if not result.is_finite():
        raise crisis_error("QUANTITY_INVALID", 422)
    exponent = result.as_tuple().exponent
    invalid_sign = result < 0 if allow_zero else result <= 0
    if (
        invalid_sign
        or not isinstance(exponent, int)
        or exponent < -12
        or (result != 0 and result.adjusted() > 25)
    ):
        raise crisis_error("QUANTITY_INVALID", 422)
    return result


def ratio(value: Decimal | str) -> Decimal:
    result = quantity(value, allow_zero=True)
    if result > 1:
        raise crisis_error("RATIO_INVALID", 422)
    return result


def normalize_code(value: str, *, maximum: int = 64) -> str:
    normalized = value.strip().upper()
    if (
        not normalized
        or len(normalized) > maximum
        or not normalized.isascii()
        or not all(character.isalnum() or character in {"_", "-", "."} for character in normalized)
    ):
        raise crisis_error("CODE_INVALID", 422)
    return normalized


def assess_reserve(
    *,
    verified: Decimal,
    committed: Decimal,
    consumption_per_day: Decimal,
    target: Decimal,
    critical_minimum: Decimal,
    warning_coverage_days: Decimal,
    critical_coverage_days: Decimal,
    confidence: Decimal,
    quality_status: QualityStatus,
) -> ReserveAssessment:
    verified_value = quantity(verified, allow_zero=True)
    committed_value = quantity(committed, allow_zero=True)
    rate = quantity(consumption_per_day, allow_zero=True)
    target_value = quantity(target)
    critical_value = quantity(critical_minimum, allow_zero=True)
    warning_days = quantity(warning_coverage_days, allow_zero=True)
    critical_days = quantity(critical_coverage_days, allow_zero=True)
    confidence_value = ratio(confidence)
    if critical_value > target_value or critical_days > warning_days:
        raise crisis_error("RESERVE_POLICY_INVALID", 422)
    if committed_value > verified_value:
        raise crisis_error("COMMITTED_EXCEEDS_VERIFIED", 422)
    if quality_status is QualityStatus.REJECTED and verified_value != 0:
        raise crisis_error("REJECTED_STOCK_CANNOT_COUNT", 422)
    with localcontext(prec=80):
        available = verified_value - committed_value
        coverage = None if rate == 0 else (available / rate).quantize(Decimal("0.000000000001"))
    if confidence_value < Decimal("0.5") or quality_status is QualityStatus.REJECTED:
        level = ReserveLevel.UNKNOWN
    elif available <= critical_value or (coverage is not None and coverage <= critical_days):
        level = ReserveLevel.CRITICAL
    elif (
        available < target_value
        or (coverage is not None and coverage <= warning_days)
        or quality_status is QualityStatus.DEGRADED
    ):
        level = ReserveLevel.WARNING
    else:
        level = ReserveLevel.NORMAL
    return ReserveAssessment(
        verified=verified_value,
        committed=committed_value,
        available=available,
        consumption_per_day=rate,
        coverage_days=coverage,
        level=level,
    )


def _distribute_steps(
    stock: int, caps: list[int], weights: list[int], ranks: list[int] | None
) -> list[int]:
    """Capped proportional allocation in whole steps. No implicit UUID tie-break."""
    result = [0] * len(caps)
    active = sorted(range(len(caps)), key=lambda i: Fraction(caps[i], weights[i]))
    total_weight = sum(weights)
    for pos, i in enumerate(active):
        if stock * weights[i] >= caps[i] * total_weight:
            result[i] = caps[i]
            stock -= caps[i]
            total_weight -= weights[i]
            continue
        # All remaining participants are below their caps at the common rate.
        residual = stock
        remainders: dict[int, int] = {}
        for j in active[pos:]:
            result[j], remainders[j] = divmod(stock * weights[j], total_weight)
            residual -= result[j]
        if ranks is not None:
            ranked = sorted(remainders, key=lambda j: (-remainders[j], ranks[j]))
            for j in ranked[:residual]:
                result[j] += 1
        break
    return result


def allocate_rations(
    *,
    eligible: list[EligibleMember],
    available: Decimal,
    protected_minimum: Decimal,
    maximum_per_member: Decimal,
    formula: RationFormula,
    issue_step: Decimal = Decimal("0.000000000001"),
    remainder_queue: Sequence[str] = (),
) -> tuple[RationShare, ...]:
    if not eligible:
        raise crisis_error("ELIGIBLE_MEMBERS_REQUIRED", 422)
    ids = {item.member_id for item in eligible}
    if len(ids) != len(eligible):
        raise crisis_error("ELIGIBLE_MEMBER_DUPLICATE", 422)
    if any(item.weight < 1 or item.weight > 100 for item in eligible):
        raise crisis_error("ELIGIBLE_WEIGHT_INVALID", 422)
    order = {key: index for index, key in enumerate(remainder_queue)}
    if remainder_queue and (len(order) != len(remainder_queue) or not ids.issubset(order)):
        raise crisis_error("RATION_QUEUE_INVALID", 422)
    ordered = sorted(eligible, key=lambda item: item.member_id)
    ranks = [order[item.member_id] for item in ordered] if order else None
    step = quantity(issue_step)
    available_value = quantity(available, allow_zero=True)
    protected = quantity(protected_minimum, allow_zero=True)
    maximum = quantity(maximum_per_member)
    with localcontext(prec=80):
        if protected > maximum or maximum % step or protected % step:
            raise crisis_error("RATION_LIMIT_INVALID", 422)
        # A fraction below a whole step stays in stock. Never round a need up.
        stock = int(available_value // step)
        caps = [
            int(
                min(
                    maximum,
                    quantity(item.need, allow_zero=True) if item.need is not None else maximum,
                )
                // step
            )
            for item in ordered
        ]
        minima = [min(int(protected // step), cap) for cap in caps]
        if stock < sum(minima):
            amounts = _distribute_steps(stock, minima, [1] * len(caps), ranks)
        else:
            weights = [
                1 if formula is RationFormula.EQUAL_PER_MEMBER else item.weight for item in ordered
            ]
            extra = _distribute_steps(
                stock - sum(minima),
                [cap - base for cap, base in zip(caps, minima, strict=True)],
                weights,
                ranks,
            )
            amounts = [base + more for base, more in zip(minima, extra, strict=True)]
        if sum(amounts) > stock:
            raise crisis_error("RATION_EXCEEDS_AVAILABLE")
        return tuple(
            RationShare(item.member_id, item.weight, amounts[i] * step)
            for i, item in enumerate(ordered)
        )
