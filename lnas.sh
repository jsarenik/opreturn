#!/bin/sh

doit() {
net=testnet
a=tb1pfees9rn5nz
test "$1" = "s" && net=signet
test "$1" = "4" && net=testnet4
test "$1" = "5" && net=testnet5
url=https://rbitcoin.space/$net/api
test "$1" = "3" && url=https://mempool.space/testnet//api
test "$1" = "m" && url=https://mutinynet.com/api
res=$(wget -qO - $url/address/$a | jq -c .)
#echo $res
#exit
test "$(echo $res | jq -r .chain_stats.funded_txo_count)" = "$(echo $res | jq -r .chain_stats.spent_txo_count)" && exit 1
shift
curl -sSL \
  "$url/address/$a/utxo" \
  | grep . || exit 1
t=$(curl -sSL \
  "$url/address/$a/utxo" \
  | jq -r ".[] | .txid, .vout, .value" \
  | paste -d " " - - - \
  | ./awklist-allfee.sh -m "$*" \
  | ./mktx.sh | ./offline-crt.py)

echo $t #| nd-all.sh
echo $t \
  | curl -X POST -sSLd @- "$url/tx" \
  | grep .
}

doit $1 $2
