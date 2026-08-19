# Helper functions to compare arrays for 'set_property FIXED_ROUTE array net'
# Extracts a pure sequence of node tokens from the evaluated Vivado route string
proc extract_nodes {route_str} {
    set tokens {}
    foreach elem $route_str {
        # Split by spaces, tabs, and parentheses to isolate node names
        foreach token [split $elem " \t\n()"] {
            # Trim any leftover braces from Tcl list stringification
            set t [string trim $token "{} "]
            if {$t ne ""} {
                lappend tokens $t
            }
        }
    }
    return $tokens
}

proc assert_routes_eq {lh rh} {
    # 1. Fast match for exact identical strings
    if {$lh eq $rh} {
        return
    }

    # 2. Extract pure, flat node sequences
    set lh_nodes [extract_nodes $lh]
    set rh_nodes [extract_nodes $rh]

    # 3. If exact sequence matches, they are structurally identical
    if {$lh_nodes eq $rh_nodes} {
        return
    }

    # 4. Find the exact point where the routes diverge (the fanout branch point)
    set div_idx -1
    set min_len [expr {[llength $lh_nodes] < [llength $rh_nodes] ? [llength $lh_nodes] : [llength $rh_nodes]}]
    
    for {set i 0} {$i < $min_len} {incr i} {
        if {[lindex $lh_nodes $i] ne [lindex $rh_nodes $i]} {
            set div_idx $i
            break
        }
    }

    # If one route is a prefix of another (e.g. VCC trees sorted differently)
    if {$div_idx == -1} {
        set div_idx $min_len
    }

    # 5. Extract the remaining nodes (the divergent tails/branches)
    set lh_tail [lrange $lh_nodes $div_idx end]
    set rh_tail [lrange $rh_nodes $div_idx end]

    # 6. If the remaining nodes are an identical set (just processed in a different branch order), it's a match!
    if {[lsort $lh_tail] eq [lsort $rh_tail]} {
        return
    }

    # 7. If we reach here, the physical routes actually use different nodes
    puts "ERROR: Route mismatch!"
    
    # Calculate exactly what nodes are missing/extra for easy debugging
    set lh_sorted [lsort $lh_tail]
    set rh_sorted [lsort $rh_tail]
    
    puts "\nGolden missing in Current:"
    foreach n $lh_sorted {
        if {[lsearch -exact $rh_tail $n] == -1} { puts "  $n" }
    }
    
    puts "\nCurrent not in Golden:"
    foreach n $rh_sorted {
        if {[lsearch -exact $lh_tail $n] == -1} { puts "  $n" }
    }

    exit 1
}