"""CLI 인터페이스"""

import click

from autogather import db
from autogather.utils import get_logger

logger = get_logger(__name__)


@click.group()
def cli():
    """autogather - 요식업 매장 폐업 추적 시스템"""
    pass


@cli.command()
@click.option("--file", "file_path", default=None, help="xlsx 파일 경로 (미지정 시 LOCALDATA 다운로드)")
@click.option("--api", is_flag=True, help="공공데이터포털 API 사용")
def collect(file_path: str | None, api: bool):
    """매장 목록 수집 (LOCALDATA 파일 또는 공공데이터 API)"""
    from autogather.collector import collect_from_api, collect_from_file

    if api:
        click.echo("공공데이터포털 API에서 수집을 시작합니다...")
        result = collect_from_api()
    else:
        if file_path:
            click.echo(f"파일에서 수집: {file_path}")
        else:
            click.echo("LOCALDATA에서 파일을 다운로드하여 수집합니다...")
        result = collect_from_file(file_path)

    click.echo(f"\n수집 결과: 총 {result['total']}건, 성공 {result['success']}건, 실패 {result['fail']}건")


@cli.command()
@click.option("--limit", default=None, type=int, help="최대 확인 건수")
def check(limit: int | None):
    """폐업 상태 확인 (국세청 API)"""
    from autogather.checker import check_status

    if limit:
        click.echo(f"폐업 상태 확인 시작 (최대 {limit}건)...")
    else:
        click.echo("전체 매장 폐업 상태 확인 시작...")

    result = check_status(limit)

    click.echo(
        f"\n확인 결과: 총 {result['total']}건, 성공 {result['success']}건, "
        f"변경 {result['changed']}건, 실패 {result['fail']}건"
    )


@cli.command()
def status():
    """DB 현황 조회"""
    db.init_db()
    conn = db.get_connection()
    try:
        stats = db.get_stats(conn)
    finally:
        conn.close()

    click.echo("\n=== 매장 DB 현황 ===")
    click.echo(f"전체 매장 수:          {stats['total']:>10,}건")
    click.echo(f"사업자번호 보유:       {stats['with_biz_no']:>10,}건")
    click.echo(f"국세청 확인 완료:      {stats['checked']:>10,}건")
    click.echo()
    click.echo("--- 국세청 상태 ---")
    click.echo(f"  계속사업자:          {stats['active']:>10,}건")
    click.echo(f"  폐업자:              {stats['closed']:>10,}건")
    click.echo(f"  휴업자:              {stats['suspended']:>10,}건")
    click.echo()
    click.echo("--- 지자체 상태 ---")
    click.echo(f"  영업:                {stats['local_영업']:>10,}건")
    click.echo(f"  폐업:                {stats['local_폐업']:>10,}건")
    click.echo(f"  휴업:                {stats['local_휴업']:>10,}건")


@cli.command()
@click.argument("biz_reg_no")
def lookup(biz_reg_no: str):
    """사업자등록번호로 매장 조회"""
    from autogather.utils import format_biz_reg_no

    normalized = format_biz_reg_no(biz_reg_no)
    if not normalized:
        click.echo(f"유효하지 않은 사업자등록번호: {biz_reg_no}")
        raise SystemExit(1)

    db.init_db()
    conn = db.get_connection()
    try:
        result = db.lookup_restaurant(conn, normalized)
    finally:
        conn.close()

    if not result:
        click.echo(f"매장을 찾을 수 없습니다: {normalized}")
        raise SystemExit(1)

    click.echo(f"\n=== 매장 정보 ({normalized}) ===")
    for key, val in result.items():
        if val is not None:
            click.echo(f"  {key}: {val}")


@cli.command()
@click.option("--days", default=90, type=int, help="보존 기간 (일)")
def cleanup(days: int):
    """오래된 체크 이력 정리"""
    db.init_db()
    conn = db.get_connection()
    try:
        count = db.cleanup_check_history(conn, days)
    finally:
        conn.close()

    click.echo(f"{days}일 이전 이력 {count}건 삭제 완료")


@cli.command()
def schedule():
    """스케줄러 시작 (데몬 모드)"""
    from autogather.scheduler import start

    click.echo("스케줄러를 시작합니다. Ctrl+C로 종료할 수 있습니다.")
    start()


@cli.command()
@click.option("--host", default="0.0.0.0", help="바인드 호스트")
@click.option("--port", default=8000, type=int, help="포트 번호")
def serve(host: str, port: int):
    """API 서버 시작 (FastAPI + 엑셀 다운로드)"""
    import uvicorn

    db.init_db()
    click.echo(f"API 서버 시작: http://{host}:{port}")
    click.echo(f"  API 문서: http://{host}:{port}/docs")
    click.echo(f"  엑셀 다운로드: http://{host}:{port}/export/excel")
    uvicorn.run("autogather.server:app", host=host, port=port)


@cli.command()
def init():
    """데이터베이스 초기화"""
    db.init_db()
    click.echo("데이터베이스가 초기화되었습니다.")


if __name__ == "__main__":
    cli()
