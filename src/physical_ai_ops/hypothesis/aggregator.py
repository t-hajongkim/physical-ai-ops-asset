from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from physical_ai_ops.schemas.models import ActionProposal, ControlMode, DiagnosisResult


class PrescriptionCatalog(BaseModel):
    domain: str = "generic"
    hypothesis_prefix: str = "hyp"
    vla_templates: dict[str, dict[str, Any]] = Field(default_factory=dict)
    rule_templates: dict[str, dict[str, Any]] = Field(default_factory=dict)
    default_vla_template: dict[str, Any] = Field(
        default_factory=lambda: {
            "scenario": "targeted_augmentation",
            "domain_randomization": {},
            "target_sim_episodes": 100,
        }
    )
    default_rule_template: dict[str, Any] = Field(
        default_factory=lambda: {
            "parameter_adjustments": {},
            "safety_guardrails": {},
        }
    )

    @classmethod
    def from_yaml(cls, path: str | Path) -> PrescriptionCatalog:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        return cls.model_validate(raw)


class RuleBasedHypothesisAggregator:
    def __init__(self, catalog: PrescriptionCatalog | None = None) -> None:
        self.catalog = catalog or PrescriptionCatalog()

    @classmethod
    def from_yaml(cls, path: str | Path) -> RuleBasedHypothesisAggregator:
        return cls(PrescriptionCatalog.from_yaml(path))

    def build_data_advice_from_counts(
        self,
        cause_counts: dict[str, int],
        *,
        windows_by_cause: dict[str, list[list[float]]] | None = None,
        top_n: int = 3,
    ) -> dict[str, Any]:
        cleaned = {k: int(v) for k, v in cause_counts.items() if int(v) > 0}
        if not cleaned:
            cleaned = {"unknown_failure": 1}
        total = sum(cleaned.values())
        ranked_causes = sorted(
            cleaned.items(), key=lambda item: (-item[1], item[0])
        )[:top_n]

        recommendations: list[dict[str, Any]] = []
        total_real = 0
        total_sim = 0

        for idx, (cause, count) in enumerate(ranked_causes, start=1):
            tpl = self.catalog.vla_templates.get(
                cause, self.catalog.default_vla_template
            )
            raw_advice = tpl.get("data_advice") or {}
            dr = tpl.get("domain_randomization") or {}
            sim_eps = int(
                raw_advice.get(
                    "recommended_sim_episodes",
                    tpl.get("target_sim_episodes", 100),
                )
            )
            real_eps = int(
                raw_advice.get(
                    "recommended_real_episodes",
                    max(20, count * 10),
                )
            )
            total_real += real_eps
            total_sim += sim_eps

            cause_windows = (windows_by_cause or {}).get(cause, [])
            share_pct = round((count / total) * 100.0, 1) if total else 0.0

            recommendations.append(
                {
                    "priority": f"P{idx}",
                    "root_cause": cause,
                    "observed_count": count,
                    "share_pct": share_pct,
                    "scenario": tpl.get("scenario", "targeted_augmentation"),
                    "title": raw_advice.get(
                        "title", f"{cause} 타깃 보강 데이터셋"
                    ),
                    "why_needed": raw_advice.get(
                        "why_needed",
                        f"{cause} 유형 실패가 {count}건({share_pct}%) 관측되어 타깃 수집이 필요합니다.",
                    ),
                    "dataset_mix": raw_advice.get(
                        "dataset_mix",
                        {
                            "real_teleop_ratio": 35,
                            "recovery_dagger_ratio": 20,
                            "sim_dr_ratio": 45,
                        },
                    ),
                    "required_modalities": list(
                        raw_advice.get(
                            "required_modalities",
                            [
                                "손목 및 오버헤드 RGB 카메라 (30Hz)",
                                "관절 위치, 토크, 액션 (qpos, effort, action)",
                            ],
                        )
                    ),
                    "collection_conditions": list(
                        raw_advice.get(
                            "collection_conditions",
                            [f"{k}: {v}" for k, v in dr.items()]
                            or ["실패 구간 전후 초기 자세 및 환경 다양화"],
                        )
                    ),
                    "quality_gate": raw_advice.get(
                        "quality_gate",
                        "30Hz 동기화, clock skew <= 20ms, 실패 구간 키프레임 확보",
                    ),
                    "recommended_real_episodes": real_eps,
                    "recommended_sim_episodes": sim_eps,
                    "domain_randomization": dr,
                    "observed_windows_sec": cause_windows,
                }
            )

        lead = recommendations[0]
        headline = (
            f"총 {total}건 이상 중 {lead['root_cause']}({lead['share_pct']}%) 최다. "
            f"상위 {len(recommendations)}개 원인 기준 실로봇 {total_real}건과 "
            f"시뮬레이션 {total_sim}건 추가 수집을 권장합니다."
        )
        return {
            "headline": headline,
            "total_diagnosed": total,
            "top_causes_covered": len(recommendations),
            "total_recommended_real_episodes": total_real,
            "total_recommended_sim_episodes": total_sim,
            "recommendations": recommendations,
        }

    def _build_data_advice_plan(
        self,
        diagnoses: list[DiagnosisResult],
        cause_counts: Counter[str],
        top_n: int = 3,
    ) -> dict[str, Any]:
        windows_by_cause: dict[str, list[list[float]]] = {}
        for d in diagnoses:
            if d.failure_window_sec is not None:
                key = d.root_cause_category or "unknown_failure"
                windows_by_cause.setdefault(key, []).append(list(d.failure_window_sec))
        return self.build_data_advice_from_counts(
            dict(cause_counts),
            windows_by_cause=windows_by_cause,
            top_n=top_n,
        )

    def build_proposal(self, diagnoses: list[DiagnosisResult]) -> ActionProposal:
        if not diagnoses:
            raise ValueError("Cannot build ActionProposal from empty diagnoses list")

        cause_counts = Counter(
            d.root_cause_category or "unknown_failure" for d in diagnoses
        )
        top_cause = sorted(
            cause_counts.items(), key=lambda item: (-item[1], item[0])
        )[0][0]

        mode_counts = Counter(d.control_mode for d in diagnoses)
        control_mode: ControlMode = sorted(
            mode_counts.items(), key=lambda item: (-item[1], item[0])
        )[0][0]

        policy_counts = Counter(d.policy_version for d in diagnoses)
        target_policy = sorted(
            policy_counts.items(), key=lambda item: (-item[1], item[0])
        )[0][0]

        verdict_breakdown = dict(sorted(Counter(d.verdict for d in diagnoses).items()))
        observed_windows = [
            list(d.failure_window_sec)
            for d in diagnoses
            if d.failure_window_sec is not None
        ]

        target_sites = sorted({d.site_id for d in diagnoses})
        target_zones = sorted({d.zone_id for d in diagnoses})
        hypothesis_id = f"{self.catalog.hypothesis_prefix}-{top_cause}-{len(diagnoses):03d}"

        sim_augmentation: dict[str, Any] | None = None
        rule_tuning: dict[str, Any] | None = None
        data_advice_plan = self._build_data_advice_plan(diagnoses, cause_counts)

        if control_mode == "vla":
            template = self.catalog.vla_templates.get(
                top_cause, self.catalog.default_vla_template
            )
            sim_augmentation = {
                **template,
                "domain": self.catalog.domain,
                "cause_counts": dict(cause_counts),
                "verdict_breakdown": verdict_breakdown,
                "observed_windows_sec": observed_windows,
                "data_advice_plan": data_advice_plan,
            }
        else:
            template = self.catalog.rule_templates.get(
                top_cause, self.catalog.default_rule_template
            )
            rule_tuning = {
                **template,
                "domain": self.catalog.domain,
                "cause_counts": dict(cause_counts),
                "verdict_breakdown": verdict_breakdown,
                "observed_windows_sec": observed_windows,
                "data_advice_plan": data_advice_plan,
            }

        return ActionProposal(
            hypothesis_id=hypothesis_id,
            control_mode=control_mode,
            target_site_ids=target_sites,
            target_zone_ids=target_zones,
            target_policy_version=target_policy,
            evidence_episodes=len(diagnoses),
            target_root_cause=top_cause,
            sim_augmentation=sim_augmentation,
            rule_tuning=rule_tuning,
        )
