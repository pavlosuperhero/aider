from api import parse_duration

def timeout_ms(raw):
    seconds = parse_duration(raw)
    return seconds * 1000
