"""Small fictional resumes for the scoring tests. No real personal data."""

from __future__ import annotations

from datetime import datetime, timezone

from tailor.design import Design
from tailor.models import (
    Bullet,
    Contact,
    Education,
    FitResult,
    JobRequirements,
    LayoutTokens,
    MasterResume,
    Role,
    SectionOrder,
    TailoredBullet,
    TailoredResume,
)

STRONG = [
    "Triaged 150+ weekly SIEM alerts in Splunk and escalated 12 confirmed incidents to the on-call lead",
    "Wrote Python scripts that pulled firewall logs into a daily report, saving 5 hours a week",
    "Ran monthly Nessus scans across 4 subnets and tracked 90% of fixes to closure within 30 days",
    "Partnered with the network team to move 40 VLANs to a new core switch with no downtime",
    "Presented a quarterly phishing report to 3 department heads and trained 25 staff on reporting",
]
WEAK = [
    "Responsible for monitoring alerts",
    "Helped with firewall changes",
    "Assisted the team with scans and other tasks as needed",
    "Worked on various tickets",
]


def master(bullets: list[str] | None = None, *, dates: str = "Jun 2023 - Present",
           second_dates: str = "May 2021 - May 2023",
           email: str | None = "alex@example.com", phone: str | None = "+1 555 010 0199",
           headings: dict[str, str] | None = None) -> MasterResume:
    bullets = STRONG if bullets is None else bullets
    return MasterResume(
        contact=Contact(name="Alex Rivera", email=email, phone=phone, location="Springfield, OH"),
        roles=[
            Role(source_id="role.a", title="Security Analyst", company="Northwind Labs", dates=dates,
                 bullets=[Bullet(source_id=f"role.a.b{i}", text=t) for i, t in enumerate(bullets, 1)]),
            Role(source_id="role.b", title="IT Support Technician", company="Contoso Print", dates=second_dates,
                 bullets=[Bullet(source_id="role.b.b1", text="Set up 40 workstations and patched 120 Windows "
                                                              "endpoints each month with WSUS"),
                          Bullet(source_id="role.b.b2", text="Documented 30 recurring fixes in a shared "
                                                              "knowledge base used by 6 technicians"),
                          Bullet(source_id="role.b.b3", text="Analyzed ticket trends weekly and proposed a "
                                                              "password reset portal adopted by 200 users")]),
        ],
        education=[Education(source_id="edu.a", institution="State University", degree="B.S. Information Systems",
                             right_text="May 2021")],
        order=SectionOrder(sections=["experience", "education"], headings=headings or {}),
    )


def tailored(m: MasterResume, requirements: JobRequirements | None = None, design: Design | None = None,
             page_fill: float | None = None) -> TailoredResume:
    bullets = [TailoredBullet(source_id=b.source_id, parent_id=r.source_id, original_text=b.text, final_text=b.text)
               for r in m.roles for b in r.bullets]
    return TailoredResume(run_id="r1", created_at=datetime.now(timezone.utc), jd_hash="j", master_hash="m",
                          prompt_version="p", model="fake", requirements=requirements or JobRequirements(),
                          fit=FitResult(), layout=LayoutTokens(), bullets=bullets,
                          role_ids=[r.source_id for r in m.roles], education_ids=[e.source_id for e in m.education],
                          design=design or Design(), page_fill=page_fill)


def jd(*skills: str) -> JobRequirements:
    return JobRequirements(skills=list(skills), years_required=3, seniority="mid")
