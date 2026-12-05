import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
_root = _here
while _root != os.path.dirname(_root):
    if os.path.exists(os.path.join(_root, "models.py")):
        break
    _root = os.path.dirname(_root)
if _root not in sys.path:
    sys.path.insert(0, _root)
os.chdir(_root)

import asyncio
from datetime import date
from sqlalchemy import select, or_, and_
from database import async_session
from models import User, CoachStudent, LevelExperience
from handlers.coach.stats import _best_training_points

def age_bucket(birth_date):
    if birth_date is None:
        return "без возраста"
    today = date.today()
    years = today.year - birth_date.year - ((today.month, today.day) < (birth_date.month, birth_date.day))
    if years < 8:
        return "До 8 лет"
    if years <= 17:
        return "8-17"
    return "18+"

async def main():
    async with async_session() as session:
        students = (await session.execute(
            select(User).where(
                User.is_approved.is_(True),
                User.is_solo.is_(False),
                or_(
                    and_(User.role == "student", User.id.in_(select(CoachStudent.student_id).distinct())),
                    and_(User.role == "coach", User.athlete_community_id.is_not(None)),
                ),
            )
        )).scalars().all()

        # best points
        data = []
        for st in students:
            bp = await _best_training_points(session, st.id)
            data.append({"user": st, "bp": bp if bp is not None else float("-inf"), "bucket": age_bucket(st.birth_date)})

        # absolute ranks
        by_exp = sorted(data, key=lambda d: (d["user"].level, d["user"].xp), reverse=True)
        by_score = sorted(data, key=lambda d: d["bp"], reverse=True)
        exp_rank = {d["user"].id: i+1 for i,d in enumerate(by_exp)}
        score_rank = {d["user"].id: i+1 for i,d in enumerate(by_score)}

        # age category ranks
        age_exp_rank = {}
        age_score_rank = {}
        for bucket in set(d["bucket"] for d in data):
            sub = [d for d in data if d["bucket"] == bucket]
            se = sorted(sub, key=lambda d: (d["user"].level, d["user"].xp), reverse=True)
            ss = sorted(sub, key=lambda d: d["bp"], reverse=True)
            for i,d in enumerate(se):
                age_exp_rank[d["user"].id] = i+1
            for i,d in enumerate(ss):
                age_score_rank[d["user"].id] = i+1

        # output sorted by exp desc
        for d in by_exp:
            st = d["user"]
            bp_str = f"{d['bp']:.1f}" if d['bp'] != float("-inf") else "—"
            print(f"{st.full_name} | exp_rank={exp_rank[st.id]} | score_rank={score_rank[st.id]} | age={d['bucket']} age_exp_rank={age_exp_rank[st.id]} | age_score_rank={age_score_rank[st.id]} | BP={bp_str} | LVL={st.level} XP={st.xp}")

if __name__ == "__main__":
    asyncio.run(main())
