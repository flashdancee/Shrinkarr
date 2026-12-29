#!/usr/bin/env bash
# Single-file FFmpeg quality search and verification.
# Invoked by server.py with a private working directory and validated parameters.
# No library traversal, installation, renaming or source removal.
set -uo pipefail
umask 077
ROOT="$(cd -- "$(dirname -- "$0")" && pwd -P)"
DATA="$ROOT"
[[ "${JT_CONTAINER:-}" == 1 ]] && DATA="$ROOT/data"
[[ "$PWD" == "$DATA"/.lab/jobs/* && "$(pwd -P)" == "$PWD" ]] || exit 2
src="$1"
[[ "$(realpath -e -- "$src")" == "$src" && -f "$src" ]] || exit 2
[[ "$src" == "$DATA/test-media/"* || ( -n "${JT_MEDIA_ROOT:-}" && "$src" == "$JT_MEDIA_ROOT/"* ) ]] || exit 2
ENCODER="${18:-x265}"
NODE="${19:-}"
case "$ENCODER" in
    x265|x264) HW=0 ;;
    qsv|nvenc|radeon) HW=1; [[ "$5" == 1280 && "$6" == 720 ]] || exit 2 ;;
    *) exit 2 ;;
esac
TEMP_DIR="$PWD"
# Some probes run in a pipeline or process substitution. Propagate a
# timeout to the parent so missing probe output can never pass verification.
ffprobe() {
    local rc=0
    timeout --foreground --kill-after=5s 90s ffprobe "$@" || rc=$?
    if (( rc == 124 || rc == 137 )); then
        touch "$TEMP_DIR/.probe-timeout"
        echo "FFprobe timed out after 90 seconds." >&2
        kill -USR1 "$$"
    fi
    return "$rc"
}
trap 'exit 124' USR1
RF_CACHE_FILE="$DATA/.lab/rf-tuned.tsv"
# Shared TV jobs use the coordinator's cache and verified output feedback.
SHARED_SERIES="${20:-0}"
DURATION_TOLERANCE_SEC=2
PROFILE_LIST=(tv movie)
profile_idx="$2"
tier="$3"
hdr="$4"
width="$5"
height="$6"
LAB_TARGET="$7|$8|$9"
audio="${10}"
MIN_SAVINGS_PERCENT="${11}"
duration="${12}"
RF_TUNE="${13}"
AUDIO_MODE="${14:-auto}"
PREVIEW="${15:-0}"
CLIP_AT="${16:-40}"
[[ "${17:-series}" == file ]] && FILE_SCOPE=1 || FILE_SCOPE=0
PROFILE_AUDIO=("tv|256|${audio}|stereo" "movie|256|${audio}|stereo")
HIGH_AUDIO_POLICY="768|${audio}|5point1"
AUDIO_DEFAULT_POLICY="256|${audio}|stereo"
HDR_AUDIO_POLICY="448|256|5point1"
NICE_CMD=(nice -n 19)
command -v ionice >/dev/null && NICE_CMD+=(ionice -c 3)
profile_target() { printf '%s' "$LAB_TARGET"; }
rf_cache_namespace() {
  printf '%s' "lab-$1-$2-$3-${height}-${audio}-${LAB_TARGET//|/-}-$RF_SAMPLE_CACHE_TAG"
  printf "@ffmpeg-%s" "$ENCODER"
  if [[ "$AUDIO_MODE" != auto ]]; then printf '@%s' "$AUDIO_MODE"; fi
}
RF_SAMPLES=6         # short chunks sampled from across the file
RF_SAMPLE_SECONDS=30 # length of each chunk
# Changing the sampling method invalidates earlier estimates without deleting
# their history. Bump this tag again if sample count/length/placement changes.
RF_SAMPLE_CACHE_TAG="samples-6x30-v1"
RF_MAX_ROUNDS=4      # sample rounds before accepting the closest result
RF_MIN=14            # never go below this (stops runaway quality/size)
RF_MAX=34            # never go above this (stops runaway ugliness)

# Starting assumption for the first jump: how many RF points halve the bitrate.
# 6 is the usual x265 figure, but it varies a lot with content — measurements
# on real files here have come out nearer 3, meaning RF changes bite harder
# than the rule of thumb suggests. Once two samples exist the script measures
# the real slope and stops relying on this number.
RF_POINTS_PER_DOUBLING=6

# RF granularity. This sets the finest bitrate adjustment available: at a slope
# of 3 points per doubling, a 0.5 step moves the bitrate about 13%, so a target
# window narrower than that can't be hit. Drop to 0.25 for tighter windows at
# the cost of more sample rounds.
RF_STEP=0.5
if (( HW )); then RF_STEP=1; RF_MAX=46; fi

# How widely to reuse a tuned RF. Compressibility is a property of the
# production — a dark, grainy or action-heavy show stays that way across every
# season — so tuning once per series and reusing it is both cheaper and more
# stable than re-measuring each season from a handful of samples.
#
#   series  one RF per show, stepping up out of "Season N" folders (default)
#   folder  one RF per directory, so each season is tuned separately
#   file    tune every file individually
RF_TUNE_SCOPE="series"
(( FILE_SCOPE )) && RF_TUNE_SCOPE=file

# Safety net for the above. After each encode the real bitrate is compared to
# the target window; if a reused RF drifts outside it by more than this much,
# the cached value is dropped so the next file re-tunes. Stops one unlucky set
# of samples from quietly misencoding an entire series.
RF_RETUNE_SLACK_PCT=15

# When a finished file misses the target, the cached RF is corrected from that
# measurement rather than thrown away. Getting the step size wrong here is
# worse than being slow: an over-correction lands too low, the next one lands
# too high, and it ping-pongs forever with no bracket to stop it.
#
# So the step is damped and capped, and the fallback slope is deliberately
# conservative — under-correcting converges, over-correcting doesn't. Once two
# finished encodes at different RFs exist for a series, the real slope is
# computed from them and none of these guesses matter any more.
RF_CORRECTION_DAMPING=0.7
RF_CORRECTION_MAX_STEP=2.5
RF_CORRECTION_SLOPE=3

log() {
	local msg
	msg="$(date '+%Y-%m-%d %H:%M:%S')  $*"
	echo "$msg"
	return 0
}

die() {
	log "FATAL: $*"
	exit 1
}

# log() prints to stdout. Inside any function whose stdout is captured by
# command substitution — rf_tune returns the chosen RF that way — logging must
# go to stderr instead, or the transcript ends up in the return value.
tlog() { log "$@" >&2; }

# Human-readable byte counts.
human() {
	awk -v b="${1:-0}" 'BEGIN{
		split("B KB MB GB TB",u," "); i=1
		while (b>=1024 && i<5) { b/=1024; i++ }
		printf (i==1 ? "%d %s" : "%.2f %s"), b, u[i]
	}'
}

profile_name() { printf '%s' "${PROFILE_LIST[$1]}"; }

# User-facing quality label. The fallback profile intentionally presents as TV
# because it uses the same bitrate and audio policy as TV content.
quality_label() {
	local profile tier_label
	profile="$(profile_name "$1")"
	case "${2:-standard}" in
	high) tier_label="High" ;;
	*) tier_label="Standard" ;;
	esac
	case "$profile" in
	movie) printf '%s-Movie' "$tier_label" ;;
	*) printf '%s-TV' "$tier_label" ;;
	esac
}

# True for an HDR source. HDR10 uses the SMPTE 2084 (PQ) transfer function and
# HLG uses ARIB STD-B67; either one means the picture will be mis-rendered if
# it's re-encoded without tone mapping.
is_hdr() {
	local ct
	ct="$(ffprobe -protocol_whitelist file -v error -select_streams v:0 -show_entries stream=color_transfer \
		-of default=nw=1:nk=1 -- "$1" | head -1)"
	case "${ct,,}" in
	smpte2084 | arib-std-b67) return 0 ;;
	esac
	return 1
}

# Duration of the first video stream in seconds. MP4 commonly exposes a numeric
# stream duration, while the Matroska muxer writes an HH:MM:SS DURATION
# tag. This is used only when the whole-container duration disagrees, because a
# late subtitle cue can extend a container without extending its video.
video_duration_seconds() {
	ffprobe -protocol_whitelist file -v error -select_streams v:0 \
		-show_entries stream=duration:stream_tags=DURATION \
		-of default=nw=1:nk=1 -- "$1" |
		awk '
			$0 == "" || $0 == "N/A" { next }
			/^[0-9]+([.][0-9]+)?$/ { print; exit }
			/^[0-9]+:[0-9]+:[0-9]+([.][0-9]+)?$/ {
				split($0, p, ":")
				printf "%.6f\n", p[1] * 3600 + p[2] * 60 + p[3]
				exit
			}
		'
}

english_subtitle_count() {
	ffprobe -protocol_whitelist file -v error -select_streams s \
		-show_entries stream=codec_name:stream_tags=language \
		-of default=nw=1 -- "$1" |
		awk -F= '
			function flush() {
				split(tolower(lang), parts, "-")
				if ((parts[1] == "eng" || parts[1] == "en" || parts[1] == "english") &&
				    codec ~ /^(subrip|srt|ass|ssa|webvtt|hdmv_pgs_subtitle|dvd_subtitle|mov_text|tx3g|eia_608)$/) {
					n++
				}
				codec = ""; lang = ""
			}
			$1 == "codec_name" { if (codec != "") flush(); codec = tolower($2) }
			$1 == "TAG:language" { lang = $2 }
			END { if (codec != "") flush(); print n + 0 }
		'
}

profile_audio() {
	local a
	for a in "${PROFILE_AUDIO[@]}"; do
		[[ "${a%%|*}" == "$1" ]] && {
			printf '%s' "${a#*|}"
			return 0
		}
	done
	printf '%s' "$AUDIO_DEFAULT_POLICY"
}

# Measure an audio track's bitrate by adding up actual packet sizes over the
# first minute. Needed because Matroska frequently carries neither a bit_rate
# field nor mkvmerge's BPS tag — and without a number, a perfectly good 128 kbps
# AAC track would be re-encoded for nothing.
audio_bitrate_probe() {
	local v stream="${2:-0}"
	# Start a minute in — opening logos and silence would drag a VBR average
	# down. Falls back to the beginning for files too short to skip into.
	v="$(_audio_bitrate_at "$1" "$stream" "60%+60")"
	[[ -n "$v" ]] || v="$(_audio_bitrate_at "$1" "$stream" "%+60")"
	printf '%s' "$v"
}

_audio_bitrate_at() {
	# key=value rather than csv: ffprobe emits packet fields in its own order
	# (pts_time before size) regardless of how they're requested, so parsing by
	# position silently reads the wrong column.
	ffprobe -protocol_whitelist file -v error -select_streams "a:$2" -read_intervals "$3" \
		-show_entries packet=size,pts_time -of default=nw=1 -- "$1" |
		awk -F= '
			$1 == "size"     { bytes += $2 }
			$1 == "pts_time" && $2 != "N/A" {
				if (first == "") first = $2
				last = $2
			}
			END {
				span = last - first
				if (span <= 0.5) span = 0     # too short to be meaningful
				if (bytes > 0 && span > 0) printf "%d", bytes * 8 / span
			}'
}

# Emit the audio budget, track count and FFmpeg flags, one per line.
audio_args_for() {
	local src="$1" profile="$2" out_ext="$3" tier="${4:-standard}" hdr="${5:-0}"
	local policy maxpass abr mixdown
	local line codec ch br lang stream_index
	local i l match have_lang=0 br_kbps can_copy track_mix total_kbps=0
	local -a codecs=() chans=() brs=() langs=()
	local -a flags=() selected=()
    local n=0 channels
	local -A seen_stream=()

	if [[ "$tier" == "high" ]]; then
		policy="$HIGH_AUDIO_POLICY"
	elif [[ "$hdr" == "1" ]]; then
		policy="$HDR_AUDIO_POLICY"
	else
		policy="$(profile_audio "$profile")"
	fi
	maxpass="${policy%%|*}"
	policy="${policy#*|}"
	abr="${policy%%|*}"
	policy="${policy#*|}"
	mixdown="${policy%%|*}"
    case "$AUDIO_MODE" in
      copy) maxpass=999999; abr="$audio"; mixdown=5point1 ;;
      stereo) maxpass=-1; abr="$audio"; mixdown=stereo ;;
      surround) maxpass=-1; abr="$audio"; mixdown=5point1 ;;
    esac

	# Walk unique audio streams. Section markers and stream indices matter because
	# MPEG-TS can repeat a stream in multiple programs. BPS is checked because
	# Matroska often omits bit_rate while mkvmerge writes the tag.
	flush_track() {
		[[ -n "$codec" ]] || return 0
		[[ -n "$stream_index" ]] || stream_index="audio-${#codecs[@]}"
		[[ -n "${seen_stream[$stream_index]:-}" ]] && return 0
		seen_stream["$stream_index"]=1
		# An untagged track is "undetermined", same as an explicit und tag.
		[[ -n "$lang" ]] || lang="und"
		codecs+=("$codec")
		chans+=("$ch")
		brs+=("$br")
		langs+=("$lang")
	}

	while IFS= read -r line; do
		case "$line" in
		'[STREAM]')
			codec=""
			ch=""
			br=""
			lang=""
			stream_index=""
			;;
		'[/STREAM]') flush_track ;;
		index=*) stream_index="${line#*=}" ;;
		codec_name=*) codec="${line#*=}" ;;
		channels=*) ch="${line#*=}" ;;
		bit_rate=*) [[ "${line#*=}" != "N/A" ]] && br="${line#*=}" ;;
		TAG:language=*) lang="${line#*=}" ;;
		TAG:BPS=*) [[ -z "$br" ]] && br="${line#*=}" ;;
		TAG:BPS-eng=*) [[ -z "$br" ]] && br="${line#*=}" ;;
		esac
	done < <(ffprobe -protocol_whitelist file -v error -select_streams a \
		-show_entries stream=index,codec_name,channels,bit_rate:stream_tags=language,BPS,BPS-eng \
		-- "$src")
	unset -f flush_track
	[[ -f "$TEMP_DIR/.probe-timeout" ]] && return 124

	if [[ ${#codecs[@]} -eq 0 ]]; then
		printf '%s\n' "__AUDIO_BUDGET_KBPS=0" "__AUDIO_TRACKS=0" "-an"
		tlog "  audio: no audio stream found"
		return 0
	fi

	# Keep only preferred languages (English or undetermined), unless none match —
	# a Korean-language film with no English track must not come out silent.
	is_preferred_lang() {
		local base="${1,,}"
		base="${base%%-*}"
		[[ "$base" == "eng" || "$base" == "en" || "$base" == "english" || "$base" == "und" ]]
	}
	for i in "${!codecs[@]}"; do
		is_preferred_lang "${langs[$i]}" && have_lang=1
	done
	for i in "${!codecs[@]}"; do
		match=0
		is_preferred_lang "${langs[$i]}" && match=1
		[[ $have_lang -eq 0 || $match -eq 1 ]] && selected+=("$i")
	done
	unset -f is_preferred_lang

    for i in "${selected[@]}"; do
        flags+=(-map "0:a:$i")
		br_kbps=""
		[[ -n "${brs[$i]}" ]] && br_kbps="$(awk -v b="${brs[$i]}" 'BEGIN{ printf "%d", b/1000 }')"
		[[ -n "$br_kbps" ]] || {
			br="$(audio_bitrate_probe "$src" "$i")"
			[[ -n "$br" ]] && br_kbps="$(awk -v b="$br" 'BEGIN{ printf "%d", b/1000 }')"
		}

		can_copy=0
        case "${codecs[$i]}" in
            aac|ac3|eac3|dts|truehd|flac|mp2|mp3|opus|vorbis|alac|pcm_*) can_copy=1 ;;
        esac

		track_mix="$mixdown"
		if [[ "$mixdown" == 5point1 ]]; then
			local ch_num=0
			[[ "${chans[$i]:-}" =~ ^[0-9]+$ ]] && ch_num="${chans[$i]}"
			if [[ "$ch_num" -eq 1 ]]; then
				track_mix="mono"
			elif [[ "$ch_num" -eq 2 ]]; then
				track_mix="stereo"
			else
				track_mix="5point1"
			fi
		fi

		if [[ $can_copy -eq 1 && ( "$AUDIO_MODE" == copy || ( -n "$br_kbps" && "$br_kbps" -le "$maxpass" ) ) ]]; then
            br_kbps="${br_kbps:-$abr}"
            flags+=("-c:a:$n" copy)
			total_kbps=$((total_kbps + br_kbps))
			tlog "  audio #$((i + 1)): ${codecs[$i]} ${chans[$i]:-?}ch ${langs[$i]} @ ${br_kbps} kbps -> passthrough"
		else
            case "$track_mix" in
                mono) channels=1 ;;
                5point1) channels=6 ;;
                *) channels=2 ;;
            esac
            flags+=("-c:a:$n" aac "-b:a:$n" "${abr}k" "-ac:a:$n" "$channels")
			total_kbps=$((total_kbps + abr))
			tlog "  audio #$((i + 1)): ${codecs[$i]} ${chans[$i]:-?}ch ${langs[$i]} @ ${br_kbps:-unknown} kbps -> AAC ${abr} kbps (${track_mix})"
		fi
        ((n+=1))
    done
    printf '%s\n' "__AUDIO_BUDGET_KBPS=$total_kbps" "__AUDIO_TRACKS=$n" "${flags[@]}"
}

# Tuned RFs persist across runs, keyed by folder (or file) plus profile.
#
# Deliberately read straight from the file rather than an in-memory map:
# rf_tune runs inside a command substitution, so anything it assigns to a shell
# variable dies with the subshell. Without this, episode 2 of a season would
# re-tune instead of reusing episode 1's result.

rf_cache_key() {
	local d base
	case "$RF_TUNE_SCOPE" in
	file)
		printf '%s' "$1"
		;;
	folder)
		dirname -- "$1"
		;;
	*) # series
		d="$(dirname -- "$1")"
		base="$(basename -- "$d")"
		# Step up out of a season folder so the whole show shares one RF.
		# Matches "Season 1", "Season 01", "S01", "Series 2", "Specials".
		if [[ "${base,,}" =~ ^(season|series)[\ ._-]*[0-9]+$ ]] ||
			[[ "${base,,}" =~ ^s[0-9]+$ ]] ||
			[[ "${base,,}" =~ ^specials?$ ]]; then
			dirname -- "$d"
		else
			printf '%s' "$d"
		fi
		;;
	esac
}

# Echoes "<rf>|<slope>|<prev_rf>|<prev_kbps>" for a namespace+key, or returns 1.
#
#   slope       RF points that halve the bitrate for this content
#   prev_rf     RF of the last FINISHED encode here
#   prev_kbps   what that encode actually produced
#
# The last two are what let a second correction compute the true slope from
# two real encodes instead of guessing at it.
#
# Records are "rf, slope, prev_rf, prev_kbps, namespace, key" — key last so paths
# containing tabs stay intact. Four- and three-field records are earlier
# layouts and still read. Later lines win, so corrections are just appended.
rf_cache_lookup() {
	[[ "$SHARED_SERIES" == 0 ]] || return 1
	[[ -f "$RF_CACHE_FILE" ]] || return 1
	local out
	out="$(awk -F'\t' -v p="$1" -v k="$2" '
		NF >= 6 && $5 == p && $6 == k { v = $1; s = $2; pr = $3; pk = $4 }
		NF == 4 && $3 == p && $4 == k { v = $1; s = $2; pr = ""; pk = "" }
		NF == 3 && $2 == p && $3 == k { v = $1; s = "";  pr = ""; pk = "" }
		END { if (v != "") printf "%s|%s|%s|%s", v, s, pr, pk }
	' "$RF_CACHE_FILE" 2>/dev/null)"
	[[ -n "$out" ]] || return 1
	printf '%s' "$out"
}

# rf_cache_put <namespace> <key> <rf> [slope] [prev_rf] [prev_kbps]
rf_cache_put() {
	[[ "$SHARED_SERIES" == 0 ]] || return 0
	printf '%s\t%s\t%s\t%s\t%s\t%s\n' \
		"$3" "${4:-}" "${5:-}" "${6:-}" "$1" "$2" >>"$RF_CACHE_FILE"
}

# Encode RF_SAMPLES short chunks spread across the file and report the average
# bitrate in kbps. Chunks are spread from 10% through 85% of the title so
# intros, credits and black frames don't dominate the answer.
rf_measure() {
	local src="$1" hb_format="$2" out_ext="$3" dur="$4" rf="$5"
	local n="$RF_SAMPLES" len="$RF_SAMPLE_SECONDS" i frac off chunk total=0 secs=0

	# Short files cannot provide all configured chunks with enough separation.
	if awk -v d="$dur" -v need=$((n * len * 2)) 'BEGIN{exit (d < need) ? 0 : 1}'; then
		n=1
		len="$(awk -v d="$dur" -v max="$RF_SAMPLE_SECONDS" \
			'BEGIN{ v=int(d/3); if (v>max) v=max; if (v<5) v=5; print v }')"
	fi

	for ((i = 0; i < n; i++)); do
		if [[ $n -eq 1 ]]; then
			frac=0.5
		else
			frac="$(awk -v i="$i" -v n="$n" 'BEGIN{ printf "%.4f", 0.10 + 0.75*i/(n-1) }')"
		fi
		off="$(awk -v d="$dur" -v f="$frac" 'BEGIN{ printf "%d", d*f }')"
		echo "@sample $((i+1)) $n $rf $len" >&2
		chunk="${TEMP_DIR}/rftune-$$-${i}.${out_ext}"
		rm -f "$chunk"

        if transcode "$chunk" "$rf" sample "$off" "$len" >&2 && [[ -s "$chunk" ]]; then
            local actual
            actual="$(ffprobe -protocol_whitelist file -v error -show_entries format=duration -of csv=p=0 -- "$chunk")"
            if [[ -f "$TEMP_DIR/.probe-timeout" ]]; then
                rm -f "$chunk"
                return 124
            fi
            if awk -v a="$actual" -v n="$len" 'BEGIN{exit !(a>0 && a>=n-1 && a<=n+1)}'; then
                total=$((total + $(stat -c '%s' -- "$chunk")))
                secs=$((secs + len))
            else
                tlog "  Skipping incomplete sample $((i+1))"
            fi
        else
            tlog "  Skipping failed sample $((i+1))"
        fi
		rm -f "$chunk"
	done

	[[ $secs -gt 0 ]] || return 1
	awk -v b="$total" -v s="$secs" 'BEGIN{ printf "%d", (b*8)/s/1000 }'
}

# Echoes the RF to use.
rf_tune() {
	local src="$1" profile="$2" hb_format="$3" out_ext="$4" dur="$5" tier="${6:-standard}" hdr="${7:-0}"
	local target tmin tmax rf mid measured round best_rf best_err err key cached cache_profile

	[[ "$RF_TUNE" -eq 1 ]] || return 0
	target="$(profile_target "$profile" "$tier" "$hdr" "$src")" || return 0

	tmin="${target%%|*}"
	target="${target#*|}"
	tmax="${target%%|*}"
	rf="${target#*|}"
	cache_profile="$(rf_cache_namespace "$profile" "$tier" "$hdr" "$src")"
	if [[ "$tier" == "high" ]]; then
		# HIGH target values are picture budgets. Samples contain audio too, so
		# add the exact planned output-audio budget before tuning total size.
		tmin=$((tmin + ${audio_budget:-0}))
		tmax=$((tmax + ${audio_budget:-0}))
	fi
	mid=$(((tmin + tmax) / 2))

	key="$(rf_cache_key "$src")"
	if cached="$(rf_cache_lookup "$cache_profile" "$key")"; then
		cached="${cached%%|*}"
		tlog "  RF ${cached} reused (tuned earlier for $(basename "$key"))"
		printf '%s' "$cached"
		return 0
	fi

	if [[ "$tier" == "high" ]]; then
		tlog "  tuning HIGH RF for ${tmin}-${tmax} kbps total (${audio_budget:-0} kbps planned audio; ${RF_SAMPLES}x${RF_SAMPLE_SECONDS}s samples)"
	else
		tlog "  tuning RF for ${tmin}-${tmax} kbps (${RF_SAMPLES}x${RF_SAMPLE_SECONDS}s samples)"
	fi
	best_rf="$rf"
	best_err=999999

	# Remember every RF measured so a round is never spent twice on the same
	# value, and track a bracket around the answer. Higher RF = lower bitrate,
	# so an RF that overshoots the window is a lower bound on the answer and
	# one that undershoots is an upper bound.
	local -A tried=()
	local bracket_lo="" bracket_hi="" bracket_lo_m="" bracket_hi_m="" next
	# How many RF points halve the bitrate for THIS content. Derived from two
	# real measurements once we have them, and cached so the post-encode
	# correction can use it instead of a generic constant.
	local learned_slope=""

	for ((round = 1; round <= RF_MAX_ROUNDS; round++)); do
		echo "@stage Sampling round $round" >&2
		measured="$(rf_measure "$src" "$hb_format" "$out_ext" "$dur" "$rf")" || {
			[[ -f "$TEMP_DIR/.probe-timeout" ]] && return 124
			tlog "  REJECT: No usable samples. Check job.log."
            return 1
		}
		echo "@measured $rf $measured" >&2
        tried["$rf"]="$measured"

		err="$(awk -v m="$measured" -v t="$mid" 'BEGIN{ d=m-t; if(d<0)d=-d; print d }')"
		if [[ "$err" -lt "$best_err" ]]; then
			best_err="$err"
			best_rf="$rf"
		fi

		if [[ "$measured" -ge "$tmin" && "$measured" -le "$tmax" ]]; then
			tlog "  RF ${rf} -> ${measured} kbps, inside ${tmin}-${tmax} (round ${round})"
			printf '%s' "$rf"
			rf_cache_put "$cache_profile" "$key" "$rf" "$learned_slope"
			return 0
		fi

		if [[ "$measured" -gt "$tmax" ]]; then
			bracket_lo="$rf" # too many bits: answer is at a higher RF
			bracket_lo_m="$measured"
		else
			bracket_hi="$rf" # too few bits: answer is at a lower RF
			bracket_hi_m="$measured"
		fi

		if [[ -n "$bracket_lo" && -n "$bracket_hi" ]]; then
			learned_slope="$(awk -v a="$bracket_lo" -v ma="$bracket_lo_m" \
				-v b="$bracket_hi" -v mb="$bracket_hi_m" 'BEGIN{
					if (ma > 0 && mb > 0 && ma != mb) {
						k = (b - a) / (log(ma/mb)/log(2))
						if (k > 0.5 && k < 20) printf "%.2f", k
					}
				}')"
			# The answer is boxed in. Two real measurements also reveal how
			# steeply THIS content responds to RF, which is often nothing like
			# the 6-points-per-doubling rule of thumb — so interpolate using
			# the measured slope, clamped inside the bracket so a bad fit can
			# still only bisect. Re-applying the fixed model here is what made
			# it ping-pong between two values.
			next="$(awk -v a="$bracket_lo" -v ma="$bracket_lo_m" \
				-v b="$bracket_hi" -v mb="$bracket_hi_m" -v t="$mid" -v st="$RF_STEP" 'BEGIN{
					v = (a + b) / 2
					if (ma > 0 && mb > 0 && ma != mb) {
						kl = (b - a) / (log(ma/mb)/log(2))
						cand = a + kl * (log(ma/t)/log(2))
						margin = (b - a) * 0.2
						if (cand > a + margin && cand < b - margin) v = cand
					}
					printf "%g", int(v/st+0.5)*st
				}')"
			tlog "  RF ${rf} -> ${measured} kbps (want ${tmin}-${tmax}), bracketed ${bracket_lo}-${bracket_hi}, trying RF ${next}"
		else
			# 6 RF points ~= 2x bitrate, so jump straight to a good guess.
			# Capped so one odd sample can't fling it to the extremes.
			next="$(awk -v rf="$rf" -v m="$measured" -v t="$mid" \
				-v k="$RF_POINTS_PER_DOUBLING" -v lo="$RF_MIN" -v hi="$RF_MAX" -v st="$RF_STEP" 'BEGIN{
					d = k*log(m/t)/log(2)
					if (d >  6) d =  6
					if (d < -6) d = -6
					v = rf + d
					v = int(v/st+0.5)*st        # snap to the RF grid
					if (v < lo) v = lo
					if (v > hi) v = hi
					printf "%g", v
				}')"
			tlog "  RF ${rf} -> ${measured} kbps (want ${tmin}-${tmax}), trying RF ${next}"
		fi

		if [[ "$next" == "$rf" ]]; then
			tlog "  RF ${rf} is as close as the limits allow"
			break
		fi
		if [[ -n "${tried[$next]:-}" ]]; then
			tlog "  RF ${next} already measured at ${tried[$next]} kbps — ${RF_STEP} steps can't split this window any finer — widen the target or lower RF_STEP"
			break
		fi
		rf="$next"
	done

	tlog "  settling on RF ${best_rf} (closest of ${RF_MAX_ROUNDS} rounds)"
	printf '%s' "$best_rf"
	rf_cache_put "$cache_profile" "$key" "$best_rf" "$learned_slope"
	return 0
}

# ---------------------------------------------------------------------------
# Compare a matched segment. A single stacked, silent browser proxy keeps both
# views on the same playback clock. The candidate uses the selected encoder.
preview_pair() {
    local source="$1" seconds="$2" quality="$3" offset length
    length="$(awk -v n="$seconds" 'BEGIN {print (n>12 ? 12 : int(n))}')"
    offset="$(awk -v n="$seconds" -v len="$length" -v at="$CLIP_AT" 'BEGIN{print int((n-len)*at/100)}')"
    echo "@stage Preview encode"
    transcode "$PWD/preview.mkv" "$quality" preview "$offset" "$length" || return 1
    echo "@stage Building comparison"
    local vf="setpts=PTS-STARTPTS,fps=25,scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p"
    local tone=""
    if [[ "$hdr" == 1 ]]; then
        tone="zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable,zscale=t=bt709:m=bt709:r=tv,"
    fi
    "${NICE_CMD[@]}" ffmpeg -nostdin -hide_banner -loglevel error -threads 3 \
        -ss "$offset" -t "$length" -protocol_whitelist file -i "$source" -i "$PWD/preview.mkv" \
        -filter_complex "[0:V:0]${tone}${vf}[left];[1:V:0]${vf}[right];[left][right]hstack=inputs=2:shortest=1[pair]" \
        -map '[pair]' -an -t "$length" -c:v libvpx-vp9 -threads 6 -row-mt 1 -tile-columns 2 \
        -deadline realtime -cpu-used 5 -crf 15 -b:v 0 "$PWD/pair.webm" || return 1
    log "  Preview at ${offset}s · ${length}s comparison"
}

# Encode one file
# ---------------------------------------------------------------------------
# $1 source path, $2 source size, $3 source duration, $4 profile index,

transcode() {
    "${NICE_CMD[@]}" python3 -E -s "$ROOT/encoders.py" "$ENCODER" "$NODE" "$src" "$1" "$2" "$hdr" "$3" "$4" "$5" "$height" "${aud_args[@]}"
}

encode_one() {
 local src="$1" src_size="$2" src_dur="$3" profile_idx="$4" tier="$5" hdr="$6"
 local tmp="$PWD/result.mkv" out_dur out_size saved_pct rc
 local out_ext=mkv out_format=matroska profile
 profile="$(profile_name "$profile_idx")"
	ffmpeg -version | sed -n '1p'
	log "  quality: $(quality_label "$profile_idx" "$tier")   container: $out_format"

	local audio_plan=() aud_args=() audio_budget=0 audio_expected=0
	mapfile -t audio_plan < <(audio_args_for "$src" "$profile" "$out_ext" "$tier" "$hdr")
	[[ -f "$TEMP_DIR/.probe-timeout" ]] && return 124
	if [[ "${audio_plan[0]:-}" =~ ^__AUDIO_BUDGET_KBPS=([0-9]+)$ ]] &&
		[[ "${audio_plan[1]:-}" =~ ^__AUDIO_TRACKS=([0-9]+)$ ]]; then
		audio_budget="${audio_plan[0]#*=}"
		audio_expected="${audio_plan[1]#*=}"
		aud_args=("${audio_plan[@]:2}")
	else
        log "REJECT: audio track selection failed"
        return 1
    fi

	# Find the RF that puts this content inside the profile's bitrate window.
	# When tuning is disabled, use that profile/tier's configured starting RF.
	local rf target
	rf="$(rf_tune "$src" "$profile" "$out_format" "$out_ext" "$src_dur" "$tier" "$hdr")"
	[[ -f "$TEMP_DIR/.probe-timeout" ]] && return 124
	if [[ -z "$rf" && "$RF_TUNE" == 1 ]]; then
        log "REJECT: sampling failed. Check job.log."
        return 1
    fi
    if [[ -z "$rf" ]]; then
		target="$(profile_target "$profile" "$tier" "$hdr" "$src")" || target="800|1100|26"
		rf="${target##*|}"
	fi

	echo "@plan $rf $audio_budget"
    log "  Encoding with $ENCODER at quality $rf"
    if [[ "$PREVIEW" == 1 ]]; then
        preview_pair "$src" "$src_dur" "$rf"
        return $?
    fi
	echo "@stage Encode"
	local start_ts
	start_ts=$(date +%s)

    transcode "$tmp" "$rf" full 0 "$src_dur"
 rc=$?
 echo "@stage Verifying"
	local elapsed=$(($(date +%s) - start_ts))
	log "  $ENCODER exited $rc after $((elapsed / 60))m$((elapsed % 60))s"

	if [[ $rc -ne 0 ]]; then
		log "  REJECT: encoder failed (see job.log)"
		rm -f "$tmp"
		return 1
	fi

	if [[ ! -s "$tmp" ]]; then
		log "  REJECT: output missing or empty"
		rm -f "$tmp"
		return 1
	fi

	# --- Verify: duration must match ---
	out_dur="$(ffprobe -protocol_whitelist file -v error -show_entries format=duration -of csv=p=0 -- "$tmp" | head -1)"
	out_dur="${out_dur//[!0-9.]/}"
	if [[ -z "$out_dur" ]]; then
		log "  REJECT: output has no readable duration (corrupt)"
		rm -f "$tmp"
		return 1
	fi

	if ! awk -v a="$src_dur" -v b="$out_dur" -v t="$DURATION_TOLERANCE_SEC" \
		'BEGIN{ d=a-b; if (d<0) d=-d; exit (d<=t ? 0 : 1) }'; then
		local container_dur="$out_dur" video_dur
		video_dur="$(video_duration_seconds "$tmp")"
		if [[ -n "$video_dur" ]] &&
			awk -v a="$src_dur" -v b="$video_dur" -v t="$DURATION_TOLERANCE_SEC" \
				'BEGIN{ d=a-b; if (d<0) d=-d; exit (d<=t ? 0 : 1) }'; then
			log "  NOTE: container duration ${container_dur}s includes a subtitle tail; video duration ${video_dur}s matches source"
			out_dur="$video_dur"
		else
			log "  REJECT: duration mismatch (source ${src_dur}s vs output ${container_dur}s, video ${video_dur:-unknown}s)"
			rm -f "$tmp"
			return 1
		fi
	fi

	# --- Verify: an HDR source got tone-mapped ---
	# A colorspace filter that didn't engage fails silently: the encode
	# succeeds, the duration matches, the size is right, and the picture is
	# grey and flat on every SDR client. The only tell is that the output still
	# carries PQ/HLG, so check the result rather than trusting the CLI filter.
	if is_hdr "$src"; then
		local out_trc out_prim
		out_trc="$(ffprobe -protocol_whitelist file -v error -select_streams v:0 -show_entries stream=color_transfer \
			-of default=nw=1:nk=1 -- "$tmp" | head -1)"
		out_prim="$(ffprobe -protocol_whitelist file -v error -select_streams v:0 -show_entries stream=color_primaries \
			-of default=nw=1:nk=1 -- "$tmp" | head -1)"
		if is_hdr "$tmp"; then
			log "  REJECT: source was HDR and the output still is (${out_trc}/${out_prim})."
			log "           the explicit --colorspace bt709 filter did not engage."
			log "           SDR clients will show this washed out; keeping the original."
			rm -f "$tmp"
			return 1
		else
			log "  HDR tone-mapped to SDR (${out_trc:-unknown}/${out_prim:-unknown})"
		fi
	fi

	# --- Verify: output actually has a video stream ---
	if ! ffprobe -protocol_whitelist file -v error -select_streams v:0 -show_entries stream=codec_name \
		-of csv=p=0 -- "$tmp" | grep -q .; then
		log "  REJECT: output has no video stream"
		rm -f "$tmp"
		return 1
	fi

	# Explicit per-track audio decisions are only safe if every selected track
	# actually made it into the output. Do not install a mysteriously silent or
	# partially mapped encode even when FFmpeg returned success.
	local out_audio_count
	out_audio_count="$(ffprobe -protocol_whitelist file -v error -select_streams a -show_entries stream=index \
		-of csv=p=0 -- "$tmp" | awk 'NF{n++} END{print n+0}')"
	if [[ "$out_audio_count" -ne "$audio_expected" ]]; then
		log "  REJECT: expected ${audio_expected} audio track(s), output has ${out_audio_count}"
		rm -f "$tmp"
		return 1
	fi

	# Verify preservation of selectable English subtitle streams.
	local src_eng_sub_count out_eng_sub_count
	src_eng_sub_count="$(english_subtitle_count "$src")"
	out_eng_sub_count="$(english_subtitle_count "$tmp")"
	if [[ "$out_eng_sub_count" -lt "$src_eng_sub_count" ]]; then
		log "  REJECT: source has ${src_eng_sub_count} selectable English subtitle track(s), output has only ${out_eng_sub_count}"
		log "          foreign-dialogue captions may be burned, but regular English subtitles must remain optional"
		rm -f "$tmp"
		return 1
	fi
	if [[ "$out_eng_sub_count" -gt "$src_eng_sub_count" ]]; then
		log "  NOTE: retained ${out_eng_sub_count} selectable English subtitle tracks (${src_eng_sub_count} standalone + embedded captions exposed by FFmpeg)"
	fi

	# --- Verify: worth keeping ---
	out_size="$(stat -c '%s' -- "$tmp" || stat -f '%z' -- "$tmp")"
	saved_pct="$(awk -v o="$src_size" -v n="$out_size" 'BEGIN{ if (o>0) printf "%.1f", (1-n/o)*100; else print 0 }')"

	# --- Learn from the finished file ---
	# A completed encode is a far better measurement than the samples: it's the
	# whole file at the exact settings, not 2.4% of it. So when the result
	# drifts outside the target, correct the cached RF from that measurement
	# rather than discarding it — otherwise the next episode re-tunes from the
	# same seed, reaches the same answer, and misses in exactly the same way.
	local out_kbps target tmin tmax mid lo hi key cached slope new_rf cache_profile
	out_kbps="$(awk -v b="$out_size" -v d="$out_dur" 'BEGIN{ if (d>0) printf "%d", (b*8)/d/1000; else print 0 }')"
	log "  result: ${out_kbps} kbps overall"

	if [[ "$SHARED_SERIES" == 0 && "$RF_TUNE" == 1 && -n "$rf" ]] && target="$(profile_target "$profile" "$tier" "$hdr" "$src")"; then
		tmin="${target%%|*}"
		target="${target#*|}"
		tmax="${target%%|*}"
		cache_profile="$(rf_cache_namespace "$profile" "$tier" "$hdr" "$src")"
		if [[ "$tier" == "high" ]]; then
			tmin=$((tmin + audio_budget))
			tmax=$((tmax + audio_budget))
		fi
		mid=$(((tmin + tmax) / 2))
		lo="$(awk -v v="$tmin" -v s="$RF_RETUNE_SLACK_PCT" 'BEGIN{ printf "%d", v*(100-s)/100 }')"
		hi="$(awk -v v="$tmax" -v s="$RF_RETUNE_SLACK_PCT" 'BEGIN{ printf "%d", v*(100+s)/100 }')"

		if [[ "$out_kbps" -lt "$lo" || "$out_kbps" -gt "$hi" ]]; then
			key="$(rf_cache_key "$src")"
			local slope_src="assumed" prev_rf="" prev_kbps=""
			slope=""
			if cached="$(rf_cache_lookup "$cache_profile" "$key")"; then
				IFS='|' read -r _ slope prev_rf prev_kbps <<<"$cached"
			fi

			# Two finished encodes at different RFs give the exact slope for
			# this content. Nothing else measures it as reliably — not the
			# samples, and certainly not a constant.
			if [[ -n "$prev_rf" && -n "$prev_kbps" ]] &&
				awk -v a="$prev_rf" -v b="$rf" -v ma="$prev_kbps" -v mb="$out_kbps" \
					'BEGIN{ exit (a != b && ma > 0 && mb > 0 && ma != mb) ? 0 : 1 }'; then
				local measured
				measured="$(awk -v a="$prev_rf" -v b="$rf" -v ma="$prev_kbps" -v mb="$out_kbps" \
					'BEGIN{ k = (b-a)/(log(ma/mb)/log(2)); if (k > 0.5 && k < 20) printf "%.2f", k }')"
				[[ -n "$measured" ]] && {
					slope="$measured"
					slope_src="measured from 2 encodes"
				}
			fi
			[[ -n "$slope" ]] || { slope="$RF_CORRECTION_SLOPE" && slope_src="assumed"; }

			new_rf="$(awk -v rf="$rf" -v m="$out_kbps" -v t="$mid" -v k="$slope" \
				-v damp="$RF_CORRECTION_DAMPING" -v cap="$RF_CORRECTION_MAX_STEP" \
				-v lo="$RF_MIN" -v hi="$RF_MAX" -v st="$RF_STEP" 'BEGIN{
					d = k * log(m/t)/log(2) * damp
					if (d >  cap) d =  cap
					if (d < -cap) d = -cap
					v = rf + d
					v = int(v/st+0.5)*st
					if (v < lo) v = lo
					if (v > hi) v = hi
					printf "%g", v
				}')"

			log "  NOTE: ${out_kbps} kbps is outside ${tmin}-${tmax} (+/-${RF_RETUNE_SLACK_PCT}%)"
			if [[ "$new_rf" == "$rf" ]]; then
				log "        RF ${rf} is already as close as RF_STEP allows — leaving it"
				rf_cache_put "$cache_profile" "$key" "$rf" "$slope" "$rf" "$out_kbps"
			else
				log "        correcting cached RF for $(basename "$key"): ${rf} -> ${new_rf}"
				log "        (slope ${slope} RF/doubling, ${slope_src})"
				rf_cache_put "$cache_profile" "$key" "$new_rf" "$slope" "$rf" "$out_kbps"
			fi
		fi
	fi


 if (( MIN_SAVINGS_PERCENT > 0 )) && awk -v p="$saved_pct" -v m="$MIN_SAVINGS_PERCENT" 'BEGIN{ exit (p < m ? 0 : 1) }'; then
   log "REJECT: ${saved_pct}% reduction is below the ${MIN_SAVINGS_PERCENT}% minimum"
   return 3
 fi
 log "Verified $out_size bytes, ${out_kbps} kbps, ${saved_pct}% reduction"
 return 0
}

echo "@stage Preparing tracks"
encode_one "$src" "$(stat -c %s -- "$src")" "$duration" "$profile_idx" "$tier" "$hdr"
exit $?
