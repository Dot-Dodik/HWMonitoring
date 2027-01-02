"""Retention-boundary acceptance in a fresh loopback DB (not endurance evidence)."""
import json
from pathlib import Path
import tempfile

from benchmark import run
from endurance import final_inventory


def exercise(_port, _token, _admin, sql, _server):
    # Two old observations fall into the same five-minute bucket, while the
    # third remains raw. The actual maintenance function must preserve counts.
    sql("""INSERT INTO checks(site,host,service,value,state,decision)
        SELECT 'synthetic','node-'||h,service,20,'OK','active'
        FROM generate_series(0,99) h CROSS JOIN
        (VALUES ('CPU'),('Memory'),('Filesystem /')) AS metrics(service)""")
    sql("""INSERT INTO samples(check_id,ts,value,state)
        SELECT id, date_trunc('hour', now()) - interval '25 hours'
                  + n * interval '30 seconds', 20, 'OK'
        FROM checks CROSS JOIN generate_series(1,2) n
        WHERE site='synthetic'""")
    sql("""INSERT INTO samples(check_id,ts,value,state)
        SELECT id, now()-interval '1 minute',20,'OK' FROM checks WHERE site='synthetic'""")
    sql("SELECT compact_samples()")
    observed = final_inventory(sql, 100, 3)
    if (observed["raw_samples"], observed["rollup_observations"]) != (300, 600):
        raise RuntimeError(f"unexpected retention split: {observed}")
    if sql("SELECT count(*),sum(observations) FROM sample_rollups") != "300|600":
        raise RuntimeError("fixture did not compact multiple observations per bucket")
    # An aggregate row count alone would miss this lost observation.
    sql("""UPDATE sample_rollups SET observations=observations-1
        WHERE check_id=(SELECT min(check_id) FROM sample_rollups)""")
    try:
        final_inventory(sql, 100, 3)
    except RuntimeError as error:
        if not str(error).startswith("final inventory differs:"):
            raise
    else:
        raise RuntimeError("lost archived observation was accepted")
    print(json.dumps(dict(profile="retention-boundary-fixture", endurance_24h=False,
                          loss_rejected=True, **observed)), flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), exercise)
