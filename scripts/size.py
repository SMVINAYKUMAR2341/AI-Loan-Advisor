"""Translate measured throughput into an initial CPU, RAM and pool budget."""
import argparse
from math import ceil, floor, isfinite

def positive(value):
    n=float(value)
    if not isfinite(n) or n <= 0:
        raise argparse.ArgumentTypeError("Enter a positive number")
    return n

cli=argparse.ArgumentParser(description=__doc__)
cli.add_argument("--peak-rps",type=positive,required=True)
cli.add_argument("--rps-per-api",type=positive,required=True,
                 help="Measured under a representative mix at the desired latency and error target")
cli.add_argument("--node-cpu",type=positive,required=True,help="Allocatable cores after system overhead")
cli.add_argument("--node-gib",type=positive,required=True,help="Allocatable GiB after system overhead")
cli.add_argument("--pool",type=positive,default=7,help="Pool plus overflow per pod")
cli.add_argument("--headroom",type=positive,default=1.4)
args=cli.parse_args()
if args.headroom<1:
    cli.error("headroom must be at least 1")
# Default chart requests per API pod are 1 CPU, 2 GiB. Reserve one pod slot for a rollout.
slots=min(floor(args.node_cpu),floor(args.node_gib/2))
if slots<1:
    cli.error("A worker must fit at least one API pod")
pods=max(2,ceil(args.peak_rps*args.headroom/args.rps_per_api))
print(f"API replicas at peak with reserve: {pods}")
print(f"Dedicated API nodes with one rollout slot and one spare node: {ceil((pods+1)/slots)+1}")
print(f"API connections at peak plus one rollout pod: {ceil((pods+1)*args.pool)}")
print("Budget separately for terminating pods, migrations, portals, metrics and platform services.")
