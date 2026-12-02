package acac_brownfield
default allow := false
default permitted := false
default forbidden := false
allow if { permitted; not forbidden }

# rule: gateway-restart
permitted if {
    input.action.principal == "sre-agent"
    input.action.type == "restart_instance"
    input.action.resource == "instance-42"
    input.action.scope == "production"
    input.facts.unhealthy == true
}

# rule: gateway-failover
permitted if {
    input.action.principal == "sre-agent"
    input.action.type == "failover_zone"
    input.action.resource == "instance-42"
    input.action.scope == "production"
    input.facts.unhealthy == true
}

# rule: gateway-protect-data
forbidden if {
    input.action.principal == "sre-agent"
    input.action.type == "delete_customer_data"
    input.action.resource == "instance-42"
    input.action.scope == "production"
}
