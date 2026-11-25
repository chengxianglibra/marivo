"""Public Session ownership and external semantic layer wiring."""

import textwrap
from pathlib import Path
from typing import Literal

import duckdb
import pytest

import marivo.analysis as mv
import marivo.semantic as ms
from marivo._definition.expressions import DeclaredMetricRef
from marivo.analysis.errors import AnalysisError
from marivo.semantic._deferred_semantics import consume_metric
from marivo.semantic._expression_values import MetricExpression
from marivo.semantic.catalog import SemanticCatalog
from tests.shared_fixtures import catalog_get, terminal_runs


def test_session_exposes_catalog_property(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    session = mv.session.get_or_create("catalog")
    assert isinstance(session.catalog, SemanticCatalog)
    assert session.catalog.workspace_dir == tmp_path


def test_session_catalog_loads_external_semantic_layer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    project_root = tmp_path / "project"
    external_models = tmp_path / "external" / "models"
    project_root.mkdir()
    (project_root / "marivo.toml").write_text(
        textwrap.dedent(
            """
            [project]
            name = "demo"

            [semantic]
            layer_paths = ["../external/models"]
            """
        ),
        encoding="utf-8",
    )
    for models_root, datasource, domain, entity, metric in (
        (project_root / "models", "local_warehouse", "sales", "orders", "revenue"),
        (external_models, "external_warehouse", "finance", "refunds", "refunds_total"),
    ):
        datasource_dir = models_root / "datasources"
        semantic_dir = models_root / "semantic" / domain
        datasource_dir.mkdir(parents=True, exist_ok=True)
        semantic_dir.mkdir(parents=True, exist_ok=True)
        (datasource_dir / f"{datasource}.py").write_text(
            f"import marivo.datasource as md\nmd.duckdb(wall_clock_timezone='UTC', name={datasource!r}, path=':memory:')\n",
            encoding="utf-8",
        )
        (semantic_dir / "_domain.py").write_text(
            f"import marivo.semantic as ms\nms.domain(name={domain!r}, owner='Mina Zhang')\n",
            encoding="utf-8",
        )
        (semantic_dir / "objects.py").write_text(
            textwrap.dedent(
                f"""
                import marivo.datasource as md
                import marivo.semantic as ms

                source = ms.ref.datasource("{datasource}")
                rows = ms.entity(name={entity!r}, datasource=source, source=md.table({entity!r}, columns={{"id": "id", "amount": "amount"}}), primary_key=["id"])

                amount_ref = ms.measure_column(name="amount", entity=rows, column="amount", additivity=ms.additive_all())
                # Named expressions
                amount = amount_ref
                @ms.metric()
                def {metric}():
                    return amount.sum()
                """
            ),
            encoding="utf-8",
        )

    monkeypatch.chdir(project_root)

    session = mv.session.get_or_create(name="external_layer_session")

    refunds = consume_metric(
        catalog_get(session.catalog, "metric:finance.refunds_total", kind="metric")
    )
    assert isinstance(refunds.node, DeclaredMetricRef)
    assert refunds.node.ref.ref.path == "finance.refunds_total"


def test_session_observe_uses_external_layer_datasource(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    project_root = tmp_path / "project"
    external_models = tmp_path / "external" / "models"
    db_path = tmp_path / "warehouse.duckdb"
    con = duckdb.connect(str(db_path))
    con.execute("CREATE TABLE refunds (id BIGINT, amount DOUBLE, occurred_at DATE)")
    con.execute(
        "INSERT INTO refunds VALUES (1, 100.0, DATE '2026-07-01'), (2, 50.0, DATE '2026-07-01')"
    )
    con.close()
    project_root.mkdir()
    (project_root / "marivo.toml").write_text(
        textwrap.dedent(
            """
            [project]
            name = "demo"

            [semantic]
            layer_paths = ["../external/models"]
            """
        ),
        encoding="utf-8",
    )
    datasource_dir = external_models / "datasources"
    semantic_dir = external_models / "semantic" / "finance"
    datasource_dir.mkdir(parents=True, exist_ok=True)
    semantic_dir.mkdir(parents=True, exist_ok=True)
    (datasource_dir / "warehouse.py").write_text(
        f"import marivo.datasource as md\nmd.duckdb(wall_clock_timezone='UTC', name='warehouse', path={str(db_path)!r})\n",
        encoding="utf-8",
    )
    (semantic_dir / "_domain.py").write_text(
        "import marivo.semantic as ms\nms.domain(name='finance', owner='Mina Zhang')\n",
        encoding="utf-8",
    )
    (semantic_dir / "objects.py").write_text(
        textwrap.dedent(
            """
            import marivo.datasource as md
            import marivo.semantic as ms

            source = ms.ref.datasource("warehouse")
            rows = ms.entity(name="refunds", datasource=source, source=md.table("refunds", columns={"id": "id", "amount": "amount", "occurred_at": "occurred_at"}), primary_key=["id"])

            amount = ms.measure_column(name="amount", entity=rows, column="amount", additivity=ms.additive_all())
            instant = ms.time_dimension_column(name="instant", entity=rows, column="occurred_at", parse=None)
            amount_value = amount
            @ms.metric()
            def refunds_total():
                return amount_value.sum(time=instant)
            """
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(project_root)

    session = mv.session.get_or_create(name="external_layer_observe", timezone="UTC")
    metric = catalog_get(session.catalog, "metric:finance.refunds_total", kind="metric")
    frame = session.observe({"refunds": metric}).compute()

    assert frame.to_pandas()["refunds"].tolist() == [150.0]
    assert terminal_runs(session) == ()


def _write_object_model(
    root: Path,
    *,
    multiplier: int = 1,
    classification: str = "region",
    numeric_column: str = "amount",
) -> None:
    """A two-row model with independently known arithmetic and classifications."""
    source = root / "models" / "datasources"
    semantic = root / "models" / "semantic" / "sales"
    source.mkdir(parents=True, exist_ok=True)
    semantic.mkdir(parents=True, exist_ok=True)
    database = root / "objects.duckdb"
    if not database.exists():
        with duckdb.connect(str(database)) as connection:
            connection.execute(
                "CREATE TABLE facts(id BIGINT, amount BIGINT, cost BIGINT, region VARCHAR, alternate VARCHAR, doubled BIGINT)"
            )
            connection.execute(
                "INSERT INTO facts VALUES (1,10,3,'east','west',20),(2,20,8,'west','east',40)"
            )
    (root / "marivo.toml").write_text('[project]\nname = "object-consumption"\n')
    (source / "warehouse.py").write_text(
        f"import marivo.datasource as md\nmd.duckdb(wall_clock_timezone='UTC', name='warehouse', path={str(database)!r})\n"
    )
    (semantic / "_domain.py").write_text(
        "import marivo.semantic as ms\nms.domain(name='sales', owner='Analytics', default=True)\n"
    )
    (semantic / "model.py").write_text(
        "import marivo.datasource as md\nimport marivo.semantic as ms\n"
        "facts = ms.entity(name='facts', datasource=ms.ref.datasource('warehouse'), source=md.table('facts'), primary_key=['id'])\n"
        f"region = ms.dimension_column(name='region', entity=facts, column={classification!r})\n"
        f"amount = ms.measure_column(name='amount', entity=facts, column={numeric_column!r}, additivity=ms.additive_all())\n"
        "cost = ms.measure_column(name='cost', entity=facts, column='cost', additivity=ms.additive_all())\n"
        "@ms.metric()\ndef revenue():\n"
        f"    return amount.sum() * {multiplier}\n"
        "@ms.metric()\ndef order_count():\n    return facts.count()\n"
        "@ms.metric()\ndef profit():\n    return (amount - cost).sum()\n"
        + "# scope revision "
        + "x" * multiplier
        + "\n"
    )


def test_named_objects_and_observe_containers_capture_independent_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    _write_object_model(tmp_path)
    monkeypatch.chdir(tmp_path)
    session = mv.session.get_or_create("object-arithmetic")
    revenue = catalog_get(session.catalog, "metric:sales.revenue", kind="metric")
    orders = catalog_get(session.catalog, "metric:sales.order_count", kind="metric")
    profit = catalog_get(session.catalog, "metric:sales.profit", kind="metric")
    assert isinstance(revenue, ms.Metric)
    assert isinstance(orders, ms.Metric)
    assert isinstance(profit, ms.Metric)
    metrics: list[MetricExpression[Literal["numeric"]]] = [revenue, orders, profit]
    pending = session.observe(metrics)
    metrics[:] = [orders]
    assert pending.output_names == ("revenue", "order_count", "profit")
    assert pending.compute().to_pandas().iloc[0].tolist() == [30, 2, 19]
    assert session.observe((revenue, orders, profit)).compute().to_pandas().iloc[0].tolist() == [
        30,
        2,
        19,
    ]
    formulas = {"average": revenue / orders}
    average = session.observe(formulas)
    formulas["average"] = revenue * 0
    assert average.compute().to_pandas()["average"].tolist() == [15]
    assert session.observe(revenue).compute().to_pandas()["revenue"].tolist() == [30]

    invalid: object
    for invalid in ([], (), {}, [revenue / orders], (revenue * 1,)):
        with pytest.raises(AnalysisError) as caught:
            session.observe(invalid)
        assert caught.value.expected and caught.value.received and caught.value.repair


def test_receiving_session_rebinds_named_leaves_but_keeps_captured_frames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    _write_object_model(tmp_path)
    monkeypatch.chdir(tmp_path)
    first = mv.session.get_or_create("scope-one")
    old = catalog_get(first.catalog, "metric:sales.revenue", kind="metric")
    assert isinstance(old, ms.Metric)
    captured = first.observe(old)
    old_definition = old.definition
    _write_object_model(tmp_path, multiplier=2)
    second = mv.session.get_or_create("scope-two")
    assert second.observe({"half": old / 2}).compute().to_pandas()["half"].tolist() == [30]
    assert captured.compute().to_pandas()["revenue"].tolist() == [30]
    assert old.definition == old_definition
    assert second.observe(old).compute().to_pandas()["revenue"].tolist() == [60]


def test_loaded_wrappers_keep_project_and_axes_do_not_gain_selection_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    project_a, project_b = tmp_path / "a", tmp_path / "b"
    _write_object_model(project_a)
    _write_object_model(project_b)
    monkeypatch.chdir(project_a)
    first = mv.session.get_or_create("first")
    entity = catalog_get(first.catalog, "entity:sales.facts", kind="entity")
    region = first.catalog.get("dimension:sales.facts.region")
    assert isinstance(entity, ms.Entity)
    assert isinstance(region, ms.Dimension)
    grouping = mv.identity(entity)
    literal = mv.coordinates(by=(grouping,), keys=(((1,),),))
    fields = mv.coordinates(by=(region,), keys=(("east",),))
    people = first.members(entity)
    other = mv.session.get_or_create("second")
    # axes carries only rules; the selected source domain remains owned by first.
    assert other.observe(
        {"size": mv.coordinates(by=people.axes, keys=(((1,),),)).count()}
    ).compute().to_pandas()["size"].tolist() == [1]
    monkeypatch.chdir(project_b)
    foreign = mv.session.get_or_create("foreign")
    metric = catalog_get(foreign.catalog, "metric:sales.revenue", kind="metric")
    assert isinstance(metric, ms.Metric)
    foreign_frame = foreign.observe(metric)


def test_reopened_session_keeps_its_pinned_definitions_after_model_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    _write_object_model(tmp_path)
    with duckdb.connect(str(tmp_path / "objects.duckdb")) as connection:
        connection.execute(
            "UPDATE facts SET amount=CASE id WHEN 1 THEN 5 ELSE 15 END, doubled=CASE id WHEN 1 THEN 10 ELSE 30 END"
        )
    monkeypatch.chdir(tmp_path)
    first = mv.session.get_or_create("retained-scopes")
    revenue = catalog_get(first.catalog, "metric:sales.revenue", kind="metric")
    assert isinstance(revenue, ms.Metric)
    pinned = first.semantic_version
    assert pinned is not None and pinned == first.catalog.version
    old = first.observe(revenue)
    _write_object_model(tmp_path, classification="alternate", numeric_column="doubled")
    assert ms.load(workspace_dir=tmp_path).version != pinned
    second = mv.session.get_or_create("retained-scopes")
    assert second.semantic_version == pinned == second.catalog.version
    classification = second.catalog.get("dimension:sales.facts.region")
    assert isinstance(classification, ms.Dimension)
    pinned_revenue = catalog_get(second.catalog, "metric:sales.revenue", kind="metric")
    assert isinstance(pinned_revenue, ms.Metric)
    current = second.observe(pinned_revenue)
    compared = current.compare({"reference": mv.baseline(old)})
    selected = compared.select({"change": compared["reference.absolute.revenue"]})
    report = selected.attribute(by=(classification,)).compute().to_pandas()
    rows = report.sort_values(report.columns[0]).reset_index(drop=True)
    assert rows.iloc[:, 0].tolist() == ["east", "west"]
    # Both endpoints read the pinned amount column, not the edited doubled column.
    assert rows["detail.current.change"].tolist() == [5, 15]
    assert rows["detail.baseline.change"].tolist() == [5, 15]
    assert rows["contribution.change"].tolist() == [0, 0]
    resumed = mv.session.resume(first.id)
    assert resumed.catalog.version == pinned


def test_reopened_session_does_not_gain_definitions_added_after_pinning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    _write_object_model(tmp_path)
    model = tmp_path / "models/semantic/sales/model.py"
    model.write_text(
        "\n".join(
            line for line in model.read_text().splitlines() if not line.startswith("region =")
        )
    )
    monkeypatch.chdir(tmp_path)
    first = mv.session.get_or_create("missing-classification")
    assert catalog_get(first.catalog, "metric:sales.revenue", kind="metric") is not None
    _write_object_model(tmp_path)
    assert "dimension:sales.facts.region" in {
        ref.key for ref in ms.load(workspace_dir=tmp_path)._index.refs
    }
    second = mv.session.get_or_create("missing-classification")
    assert second.semantic_version == first.semantic_version
    with pytest.raises(ms.errors.SemanticError):
        second.catalog.get("dimension:sales.facts.region")
