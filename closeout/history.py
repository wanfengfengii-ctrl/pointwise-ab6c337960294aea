def read_close(reports, close_id):
    report = reports.read_signed(close_id)
    if report is None:
        raise LookupError('signed closeout not found')
    return report
