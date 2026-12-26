from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.db import Base, make_engine
from app.models import Dish, Restaurant
from app.seed import seed_database


def test_seed_is_idempotent_and_preserves_counts_and_edge_cases(tmp_path):
    db_file = tmp_path / "test_seed.db"
    engine = make_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    with Session() as db:
        first_r, first_d = seed_database(db)
        second_r, second_d = seed_database(db)

        assert (first_r, first_d) == (120, 3000)
        assert (second_r, second_d) == (120, 3000)

        r_total = db.scalar(select(func.count()).select_from(Restaurant))
        d_total = db.scalar(select(func.count()).select_from(Dish))
        assert r_total == 120
        assert d_total == 3000

        # Exact dataset IDs preserved
        assert db.get(Restaurant, "R001") is not None
        assert db.get(Dish, "D0001") is not None

        # Closed restaurants remain marked closed
        r013 = db.get(Restaurant, "R013")
        assert r013 is not None and r013.is_open is False

        # Spice level 0 is accepted and stored intact
        zero_spice = db.scalar(select(func.count()).select_from(Dish).where(Dish.spice_level == 0))
        assert zero_spice == 430

        # Allergens are stored as a Python list
        d0003 = db.get(Dish, "D0003")
        assert d0003 is not None
        assert isinstance(d0003.allergens, list)
        assert d0003.allergens == ["gluten", "tree_nut"]

    engine.dispose()
