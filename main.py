from __future__ import annotations

import asyncio
import sys
from datetime import datetime
from pathlib import Path

import click

from wizztrip.config import SearchConfig
from wizztrip.cache import (
    HISTORY_FILE,
    load_history,
    merge_result_from_history,
    save_history,
    update_history,
)
from wizztrip.api_client import WizzApiClient
from wizztrip.duration import enrich_arrival_times
from wizztrip.export import export_excel, export_json
from wizztrip.prompts import _parse_date, _parse_destinations, _parse_time, prompt_search_config
from wizztrip.schedule_table import (
    build_trip_schedule_pairs,
    render_terminal_table,
    result_has_timely_anchor_return,
)
from wizztrip.scraper import WizzTripScraper


def _load_yaml_defaults(path: Path | None) -> SearchConfig | None:
    if path is None or not path.exists():
        return None
    return SearchConfig.load(path)


def _config_from_cli(
    origin: str,
    outbound_date: str,
    return_date: str,
    earliest_departure: str | None,
    latest_return: str | None,
    destinations: str,
    limit: int | None,
    browser_times: bool | None,
    headless: bool | None,
    anywhere: bool | None,
    all_routes: bool | None,
    defaults: SearchConfig | None,
) -> SearchConfig:
    outbound = _parse_date(outbound_date, "Outbound date")
    ret = _parse_date(return_date, "Return date")
    if ret < outbound:
        raise click.ClickException("Return date must be on or after outbound date.")
    return SearchConfig(
        origin=origin.upper(),
        outbound_from=outbound,
        outbound_to=outbound,
        return_from=ret,
        return_to=ret,
        destinations=_parse_destinations(destinations),
        delay_seconds=defaults.delay_seconds if defaults else 2,
        headless=headless if headless is not None else (defaults.headless if defaults else True),
        output_dir=defaults.output_dir if defaults else Path("output"),
        browser_times=browser_times if browser_times is not None else (defaults.browser_times if defaults else True),
        anywhere=anywhere if anywhere is not None else (defaults.anywhere if defaults else False),
        all_routes=all_routes if all_routes is not None else (defaults.all_routes if defaults else False),
        limit=limit,
        earliest_departure=_parse_time(earliest_departure, "Earliest take-off")
        if earliest_departure
        else None,
        latest_return=_parse_time(latest_return, "Latest return") if latest_return else None,
    )


def _resolve_config(
    config_path: Path | None,
    batch: bool,
    origin: str | None,
    outbound_date: str | None,
    return_date: str | None,
    outbound_from: str | None,
    return_from: str | None,
    earliest_departure: str | None,
    latest_return: str | None,
    destinations: str | None,
    limit: int | None,
    browser_times: bool | None,
    headless: bool | None,
    anywhere: bool | None,
    all_routes: bool | None,
) -> SearchConfig:
    yaml_path = config_path or Path("config.yaml")
    defaults = _load_yaml_defaults(yaml_path)

    outbound = outbound_date or outbound_from
    ret = return_date or return_from
    has_full_cli = bool(outbound and ret)

    if batch:
        if defaults is None:
            raise click.ClickException(f"No config file found at {yaml_path}.")
        config = defaults
    elif has_full_cli:
        config = _config_from_cli(
            origin=origin or (defaults.origin if defaults else "WAW"),
            outbound_date=outbound,  # type: ignore[arg-type]
            return_date=ret,  # type: ignore[arg-type]
            earliest_departure=earliest_departure,
            latest_return=latest_return,
            destinations=destinations or "",
            limit=limit,
            browser_times=browser_times,
            headless=headless,
            anywhere=anywhere,
            all_routes=all_routes,
            defaults=defaults,
        )
    else:
        config = prompt_search_config(defaults)
        if limit is not None:
            config.limit = limit

    if batch or has_full_cli:
        if origin:
            config.origin = origin.upper()
        if destinations is not None:
            config.destinations = _parse_destinations(destinations)
        if limit is not None:
            config.limit = limit
        if earliest_departure:
            config.earliest_departure = _parse_time(earliest_departure, "Earliest take-off")
        if latest_return:
            config.latest_return = _parse_time(latest_return, "Latest return")
        if browser_times is not None:
            config.browser_times = browser_times
        if headless is not None:
            config.headless = headless
        if anywhere is not None:
            config.anywhere = anywhere
        if all_routes is not None:
            config.all_routes = all_routes

    return config


def _terminal_log(message: str, indent: int = 0) -> None:
    click.echo("  " * indent + message)
    sys.stdout.flush()


async def _run_scan(config: SearchConfig) -> tuple[Path, Path, int, int, Path]:
    if (
        not config.destinations
        and not config.all_routes
        and not config.anywhere
    ):
        config.all_routes = True
        click.echo(
            "Scanning all routes with +/-2 day farechart window "
            "(use --limit N to scan fewer routes; --anywhere skips this for a quick anchor-date search)."
        )

    scan_limit: int | None = None
    if not config.anywhere:
        scan_limit = config.limit if not config.destinations else None
        if config.destinations and config.limit is not None:
            config.destinations = config.destinations[: config.limit]

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = config.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    excel_path = output_dir / f"wizztrip_{timestamp}.xlsx"
    json_path = output_dir / f"wizztrip_{timestamp}.json"

    async with WizzTripScraper(config, log=_terminal_log) as scraper:
        if not config.anywhere and scan_limit is not None:
            destinations = await scraper.list_destinations()
            limited = dict(list(destinations.items())[:scan_limit])
            scraper.config.destinations = list(limited.keys())
            scraper._destination_names = limited

        results = await scraper.scan_all()

    async with WizzApiClient() as api:
        map_data = await api.load_map()
    enrich_arrival_times(results, config.origin, map_data)

    history = load_history(HISTORY_FILE)
    cached_routes = len(history.get("routes", {}))
    if cached_routes:
        click.echo(f"Loaded history: {cached_routes} routes from {HISTORY_FILE}")
        sys.stdout.flush()
    for result in results:
        merge_result_from_history(result, config.origin, history)
    update_history(history, results, config.origin)
    save_history(history, HISTORY_FILE)

    export_excel(results, config, excel_path)
    export_json(results, config, json_path)
    available = sum(1 for r in results if result_has_timely_anchor_return(r, config))

    schedule_rows = build_trip_schedule_pairs(results, config)
    click.echo("")
    click.echo("-- Trip schedule --")
    click.echo(render_terminal_table(schedule_rows))

    click.echo("")
    click.echo("-- Export --")
    click.echo(f"  Routes scanned:     {len(results)}")
    click.echo(f"  Round trips found:  {available}")
    click.echo(f"  Outbound flights:   {sum(len(r.outbound_flights) for r in results)}")
    click.echo(f"  Return flights:     {sum(len(r.return_flights) for r in results)}")

    return excel_path, json_path, available, len(results), HISTORY_FILE


@click.command(context_settings={"help_option_names": ["-h", "--help"]})
@click.option("--config", "config_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--batch", is_flag=True, help="Skip prompts; run using config.yaml.")
@click.option("--origin", default=None, help="Departure airport IATA code (default WAW).")
@click.option("--outbound-date", default=None, help="Outbound date YYYY-MM-DD.")
@click.option("--return-date", default=None, help="Return date YYYY-MM-DD.")
@click.option("--outbound-from", default=None, hidden=True, help=click.style("deprecated", dim=True))
@click.option("--return-from", default=None, hidden=True, help=click.style("deprecated", dim=True))
@click.option("--earliest-departure", default=None, help="Earliest take-off HH:MM (optional).")
@click.option("--latest-return", default=None, help="Latest return HH:MM (optional).")
@click.option("--destinations", default=None, help="Comma-separated destination codes.")
@click.option("--limit", type=int, default=None, help="Check only the first N destinations.")
@click.option(
    "--browser-times/--no-browser-times",
    default=None,
    help="Fetch scheduled landing times from Wizz website (default: on).",
)
@click.option(
    "--headless/--no-headless",
    default=None,
    help="With --browser-times: hidden browser (default) vs minimized Chrome window.",
)
@click.option(
    "--anywhere",
    is_flag=True,
    default=None,
    help="Quick anchor-date search only (no +/-2 day window; may rate-limit follow-up calls).",
)
@click.option(
    "--all-routes",
    is_flag=True,
    default=None,
    help="Scan every route via farechart (slow; may hit API rate limits).",
)
def main(
    config_path: Path | None,
    batch: bool,
    origin: str | None,
    outbound_date: str | None,
    return_date: str | None,
    outbound_from: str | None,
    return_from: str | None,
    earliest_departure: str | None,
    latest_return: str | None,
    destinations: str | None,
    limit: int | None,
    browser_times: bool | None,
    headless: bool | None,
    anywhere: bool | None,
    all_routes: bool | None,
) -> None:
    """Scan Wizz Air routes and export results to Excel."""
    config = _resolve_config(
        config_path=config_path,
        batch=batch,
        origin=origin,
        outbound_date=outbound_date,
        return_date=return_date,
        outbound_from=outbound_from,
        return_from=return_from,
        earliest_departure=earliest_departure,
        latest_return=latest_return,
        destinations=destinations,
        limit=limit,
        browser_times=browser_times,
        headless=headless,
        anywhere=anywhere,
        all_routes=all_routes,
    )

    excel_path, json_path, available, total, history_path = asyncio.run(_run_scan(config))
    click.echo("")
    click.echo(f"Done. {available}/{total} destinations match your dates and times.")
    click.echo(f"Excel:   {excel_path.resolve()}")
    click.echo(f"JSON:    {json_path.resolve()}")
    click.echo(f"History: {history_path.resolve()}")


if __name__ == "__main__":
    main()
