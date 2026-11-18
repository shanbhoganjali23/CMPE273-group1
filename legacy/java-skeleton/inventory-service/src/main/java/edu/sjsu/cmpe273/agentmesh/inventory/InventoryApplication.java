package edu.sjsu.cmpe273.agentmesh.inventory;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication(scanBasePackages = {
        "edu.sjsu.cmpe273.agentmesh.inventory",
        "edu.sjsu.cmpe273.agentmesh.common"
})
public class InventoryApplication {
    public static void main(String[] args) {
        SpringApplication.run(InventoryApplication.class, args);
    }
}
