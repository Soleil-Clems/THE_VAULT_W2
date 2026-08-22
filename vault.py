import sys
import logging

def build():
  print("build")

def query():
  print("query")

def explain():
  print("explain")

def stats():
  print("stats")


def options(option):
  match option:
    case "build":
      build()
    case "query":
      query()
    case "explain":
      explain()
    case "stats":
      stats()

try:
  command = sys.argv[1]
  options(command)
except  IndexError:
  logging.error("Command not found")