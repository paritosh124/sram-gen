# A small chip around the memory; test_chip.py fills in the names
set hd $::env(PDK_ROOT)/sky130A/libs.ref/sky130_fd_sc_hd
read_lef $hd/techlef/sky130_fd_sc_hd__nom.tlef
read_lef $hd/lef/sky130_fd_sc_hd.lef
read_lef $::env(LEF)
read_liberty $hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib.gz
read_verilog chip.v
link_design chip
create_clock -name clk -period 20 [get_ports clk]
set die [split $::env(DIE)]; set at [split $::env(AT)]
initialize_floorplan -die_area $die -core_area [list 10 10 [expr [lindex $die 2]-10] [expr [lindex $die 3]-10]] -site unithd
make_tracks
place_inst -cell $::env(MACRO) -name memory -origin $at -orientation R0 -status FIRM
cut_rows -halo_width_x 6 -halo_width_y 6
tapcell -tapcell_master sky130_fd_sc_hd__tapvpwrvgnd_1 -distance 13 -halo_width_x 6 -halo_width_y 6
add_global_connection -net VDD -inst_pattern .* -pin_pattern {^VPWR$|^VPB$|^vdd$} -power
add_global_connection -net VSS -inst_pattern .* -pin_pattern {^VGND$|^VNB$|^gnd$} -ground
global_connect
set_voltage_domain -power VDD -ground VSS
define_pdn_grid -name core -voltage_domains Core -pins met5
add_pdn_stripe -grid core -layer met1 -width 0.48 -followpins
add_pdn_stripe -grid core -layer met4 -width 1.6 -pitch 50 -offset 5
add_pdn_stripe -grid core -layer met5 -width 1.6 -pitch 20 -offset 5
add_pdn_connect -grid core -layers {met1 met4}
add_pdn_connect -grid core -layers {met4 met5}
define_pdn_grid -macro -name memory -instances memory -grid_over_pg_pins -halo {2 2}
add_pdn_connect -grid memory -layers {met4 met5}
pdngen
place_pins -hor_layers met3 -ver_layers met2
set_routing_layers -signal met1-met5 -clock met1-met5
global_placement -density 0.3
detailed_placement
global_route
# Diodes, because Magic counts the wires on both sides of a jumper together, as if it were not there
repair_antennas sky130_fd_sc_hd__diode_2 -iterations 5 -diode_only
detailed_route -output_drc drc.rpt -output_maze maze.log -verbose 1
check_placement -verbose
filler_placement {sky130_fd_sc_hd__fill_1 sky130_fd_sc_hd__fill_2 sky130_fd_sc_hd__fill_4 sky130_fd_sc_hd__fill_8}
global_connect
check_antennas -report_file antenna.rpt
check_power_grid -net VDD
check_power_grid -net VSS
write_def routed.def
# Every connection, for the comparison with the merged layout
set out [open connections.txt w]
foreach inst [[ord::get_db_block] getInsts] {
  foreach pin [$inst getITerms] {
    set net [$pin getNet]
    set net [expr {$net eq "NULL" ? "-" : [$net getName]}]
    puts $out "[$inst getName] [[$inst getMaster] getName] [[$pin getMTerm] getName] $net"
  }
}
close $out
